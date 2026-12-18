#!/usr/bin/env bash
# MTS-001 / MTS-008: Clean upstream Hermes Core + MAX plugin installation & smoke runner.
# Runs in a fresh disposable directory so no prior state or production credentials are touched.
#
# Usage:
#   ./test-stand/run_clean_install.sh [--core-ref <tag|sha|main>] [--plugin-source <path|url>] \
#       [--report-dir <dir>] [--python <bin>] [--keep-tmp]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

CORE_REPO="${HERMES_CORE_REPO:-https://github.com/NousResearch/hermes-agent.git}"
CORE_REF=""
PLUGIN_SOURCE="${REPO_ROOT}"
REPORT_DIR="${REPO_ROOT}/test-stand/reports"
PYTHON_BIN="${PYTHON_BIN:-python3}"
KEEP_TMP=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --core-ref) CORE_REF="$2"; shift 2 ;;
    --plugin-source) PLUGIN_SOURCE="$2"; shift 2 ;;
    --report-dir) REPORT_DIR="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --keep-tmp) KEEP_TMP=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

WORK_DIR="$(mktemp -d -t hermes-max-clean-XXXXXX)"
cleanup() {
  if [[ "${KEEP_TMP}" -eq 0 ]]; then
    rm -rf "${WORK_DIR}"
  else
    echo "Kept workspace: ${WORK_DIR}"
  fi
}
trap cleanup EXIT

mkdir -p "${REPORT_DIR}"
RUN_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
INSTALL_LOG="${WORK_DIR}/install.log"
SMOKE_JSON="${REPORT_DIR}/smoke-${RUN_STAMP}.json"
SMOKE_MD="${REPORT_DIR}/smoke-${RUN_STAMP}.md"
FINAL_JSON="${REPORT_DIR}/clean-${RUN_STAMP}.json"

# 1. Resolve upstream Core ref to an immutable commit SHA
if [[ -z "${CORE_REF}" ]]; then
  CORE_REF="$(git ls-remote --tags --refs --sort=-v:refname "${CORE_REPO}" 'v*' | head -n1 | awk '{print $2}' | sed 's|refs/tags/||')"
  if [[ -z "${CORE_REF}" ]]; then
    CORE_REF="main"
  fi
fi

CORE_DIR="${WORK_DIR}/hermes-core"
git init -q "${CORE_DIR}"
git -C "${CORE_DIR}" remote add origin "${CORE_REPO}"
git -C "${CORE_DIR}" fetch --no-tags --depth=1 origin "${CORE_REF}" >>"${INSTALL_LOG}" 2>&1
git -C "${CORE_DIR}" checkout -q --detach FETCH_HEAD
CORE_SHA="$(git -C "${CORE_DIR}" rev-parse HEAD)"

# 2. Isolated Python environment + Core install
VENV_DIR="${WORK_DIR}/venv"
if command -v uv >/dev/null 2>&1 && [[ -f "${CORE_DIR}/uv.lock" ]]; then
  (
    cd "${CORE_DIR}"
    UV_PROJECT_ENVIRONMENT="${VENV_DIR}" uv sync --frozen --python "${PYTHON_BIN}" >>"${INSTALL_LOG}" 2>&1
    uv pip install --python "${VENV_DIR}/bin/python" pip >>"${INSTALL_LOG}" 2>&1
  )
else
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
  "${VENV_DIR}/bin/python" -m pip install --upgrade pip >>"${INSTALL_LOG}" 2>&1
  "${VENV_DIR}/bin/python" -m pip install -e "${CORE_DIR}" >>"${INSTALL_LOG}" 2>&1
fi

HERMES_BIN="${VENV_DIR}/bin/hermes"
VENV_PY="${VENV_DIR}/bin/python"
export HERMES_HOME="${WORK_DIR}/hermes-home"
mkdir -p "${HERMES_HOME}"
# Drop any ambient MAX_* vars
while IFS='=' read -r k _; do
  [[ "${k}" == MAX_* ]] && unset "${k}"
done < <(env)

HERMES_VER="$("${HERMES_BIN}" --version 2>&1 | tr '\n' ' ' | xargs || true)"

# 3. Install plugin via supported CLI path & check admission (even on exit 0)
INSTALL_OK=1
INSTALL_ERR=""
{
  "${HERMES_BIN}" plugins install "${PLUGIN_SOURCE}" --enable --yes || \
    "${HERMES_BIN}" plugins install "${PLUGIN_SOURCE}" --enable
  "${HERMES_BIN}" plugins list
  "${HERMES_BIN}" plugins show max-platform || true
  "${HERMES_BIN}" plugins validate "${HERMES_HOME}/plugins/max-platform"
} >"${WORK_DIR}/plugin-cli.log" 2>&1 || { INSTALL_OK=0; INSTALL_ERR="plugin CLI failed"; }

if grep -qE 'dependency preparation failed:|Python dependencies not installed' "${WORK_DIR}/plugin-cli.log"; then
  INSTALL_OK=0
  INSTALL_ERR="dependency preparation warning detected despite CLI exit 0"
fi

if [[ "${INSTALL_OK}" -ne 1 ]]; then
  echo "MTS-001 FAILED: ${INSTALL_ERR}" >&2
  tail -n 80 "${WORK_DIR}/plugin-cli.log" >&2
  "${VENV_PY}" - <<PY >"${FINAL_JSON}"
import json
print(json.dumps({
    "schema": "hermes-max-test-stand-clean/v1",
    "ok": False,
    "core_ref": "${CORE_REF}",
    "core_sha": "${CORE_SHA}",
    "hermes_version": "${HERMES_VER}",
    "plugin_source": "${PLUGIN_SOURCE}",
    "mts_001": {"status": "fail", "error": "${INSTALL_ERR}"},
}, indent=2))
PY
  exit 1
fi

# 4. Run smoke suite against the freshly installed plugin
SMOKE_RC=0
"${VENV_PY}" "${SCRIPT_DIR}/run_smoke.py" \
  --mode adapter \
  --python "${VENV_PY}" \
  --plugin-root "${HERMES_HOME}/plugins/max-platform" \
  --json-out "${SMOKE_JSON}" \
  --md-out "${SMOKE_MD}" || SMOKE_RC=$?

"${VENV_PY}" - <<PY >"${FINAL_JSON}"
import json
from pathlib import Path
smoke = json.loads(Path("${SMOKE_JSON}").read_text(encoding="utf-8")) if Path("${SMOKE_JSON}").is_file() else {}
print(json.dumps({
    "schema": "hermes-max-test-stand-clean/v1",
    "ok": (${SMOKE_RC} == 0),
    "core_ref": "${CORE_REF}",
    "core_sha": "${CORE_SHA}",
    "hermes_version": "${HERMES_VER}",
    "plugin_source": "${PLUGIN_SOURCE}",
    "mts_001": {"status": "pass"},
    "smoke": smoke,
}, indent=2))
PY

echo "Report written: ${FINAL_JSON}"
exit "${SMOKE_RC}"
