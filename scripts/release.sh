#!/usr/bin/env bash
# Create a release tag only after GitHub Actions succeeded for HEAD.
#
# Preparation order (all changes are committed before invoking this script):
#   1. bump plugin.yaml/pyproject.toml and both changelogs;
#   2. push main to origin (GitHub) and wait for the CI run for that exact commit;
#   3. run: GITHUB_TOKEN=... ./scripts/release.sh vX.Y.Z <github-actions-run-id>.
#
# GitHub is the source of truth. The tag is pushed to origin first; if a
# `gitea` mirror remote is configured it is updated only after origin succeeds.
# The script deliberately does not generate or commit changelogs: doing so after
# CI would make the tag point at a commit that CI did not test.
set -euo pipefail

if [[ $# -ne 2 || ! "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.-]+)?$ ]]; then
  echo "Usage: GITHUB_TOKEN=... $0 vX.Y.Z <successful-github-actions-run-id>" >&2
  exit 1
fi

VERSION="$1"
CI_RUN_ID="$2"
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_DIR"

if [[ "$(git rev-parse --abbrev-ref HEAD)" != "main" ]]; then
  echo "ERROR: releases can only be tagged from main." >&2
  exit 1
fi
if [[ -n "$(git status --porcelain)" ]]; then
  echo "ERROR: working tree is not clean." >&2
  exit 1
fi
: "${GITHUB_TOKEN:?Set GITHUB_TOKEN to a token that can read GitHub Actions runs.}"

git fetch --quiet origin main --tags
HEAD_SHA="$(git rev-parse HEAD)"
ORIGIN_MAIN_SHA="$(git rev-parse origin/main)"
if [[ "$HEAD_SHA" != "$ORIGIN_MAIN_SHA" ]]; then
  echo "ERROR: local main ($HEAD_SHA) is not the current origin/main ($ORIGIN_MAIN_SHA)." >&2
  exit 1
fi

HAS_GITEA=0
if git remote get-url gitea >/dev/null 2>&1; then
  HAS_GITEA=1
  git fetch --quiet gitea main --tags
  GITEA_MAIN_SHA="$(git rev-parse gitea/main)"
  if [[ "$HEAD_SHA" != "$GITEA_MAIN_SHA" ]]; then
    echo "ERROR: local main ($HEAD_SHA) is not the current gitea/main ($GITEA_MAIN_SHA); push the mirror first." >&2
    exit 1
  fi
fi

TAG_VERSION="${VERSION#v}"
PLUGIN_VERSION="$(awk '/^version:/ {print $2; exit}' plugin.yaml)"
if [[ "$PLUGIN_VERSION" != "$TAG_VERSION" ]]; then
  echo "ERROR: plugin.yaml version ($PLUGIN_VERSION) does not match $VERSION." >&2
  exit 1
fi

# These checks validate that the committed release notes and configuration
# describe this exact release candidate. The remote CI check below remains the
# authority for the complete matrix, security scan, and dependency audits.
python scripts/check-doc-claims.py
python scripts/check-config-reference.py
python scripts/check-ru-en-parity.py

REMOTE_URL="$(git remote get-url origin)"
if [[ "$REMOTE_URL" =~ ^https://([^/]+)/([^/]+)/([^/]+?)(\.git)?$ ]]; then
  GITHUB_HOST="${BASH_REMATCH[1]}"
  REPO_OWNER="${BASH_REMATCH[2]}"
  REPO_NAME="${BASH_REMATCH[3]}"
elif [[ "$REMOTE_URL" =~ ^git@([^:]+):([^/]+)/([^/]+?)(\.git)?$ ]]; then
  GITHUB_HOST="${BASH_REMATCH[1]}"
  REPO_OWNER="${BASH_REMATCH[2]}"
  REPO_NAME="${BASH_REMATCH[3]}"
else
  echo "ERROR: unsupported origin remote URL: $REMOTE_URL" >&2
  exit 1
fi
if [[ "$GITHUB_HOST" != "github.com" ]]; then
  echo "ERROR: release verification requires a github.com origin (got $GITHUB_HOST)." >&2
  exit 1
fi
API_BASE="https://api.github.com/repos/$REPO_OWNER/$REPO_NAME"

# Never put the API token in curl command-line arguments/process metadata.
# curl reads the header lines from stdin via --config -.
github_get() {
  local token escaped
  token="$GITHUB_TOKEN"
  case "$token" in
    *$'\r'*|*$'\n'*) return 1 ;;
  esac
  escaped="${token//\\/\\\\}"
  escaped="${escaped//\"/\\\"}"
  printf 'header = "Authorization: Bearer %s"\nheader = "Accept: application/vnd.github+json"\nheader = "User-Agent: hermes-max-release"\n' \
    "$escaped" |
    curl --fail --silent --show-error --config - "$1"
}

RUN_JSON="$(github_get "$API_BASE/actions/runs/$CI_RUN_ID")"
JOBS_JSON="$(github_get "$API_BASE/actions/runs/$CI_RUN_ID/jobs?per_page=100")"

RUN_JSON="$RUN_JSON" JOBS_JSON="$JOBS_JSON" python - "$HEAD_SHA" "$CI_RUN_ID" <<'PY'
import json
import os
import sys

expected_sha, run_id = sys.argv[1:]
run = json.loads(os.environ["RUN_JSON"])
jobs_response = json.loads(os.environ["JOBS_JSON"])
run_sha = run.get("head_sha") or run.get("head_commit", {}).get("id")
if run.get("status") != "completed" or run.get("conclusion") != "success" or run_sha != expected_sha:
    raise SystemExit(
        f"GitHub Actions run {run_id} is not a successful completed run for HEAD: "
        f"status={run.get('status')!r}, conclusion={run.get('conclusion')!r}, "
        f"head_sha={run_sha!r}, expected={expected_sha!r}"
    )

jobs = jobs_response.get("jobs", []) if isinstance(jobs_response, dict) else jobs_response
if not jobs:
    raise SystemExit(f"GitHub Actions run {run_id} returned no jobs; refusing to tag.")
required = (
    "test-minimum-core", "test", "test-current-core",
    "Native upload portability", "security", "dependency-audit",
)
names = [str(job.get("name", "")) for job in jobs]
missing = [
    name for name in required
    if not any(job_name == name or job_name.startswith(name + " ") for job_name in names)
]
failed = [
    job.get("name", "<unnamed>")
    for job in jobs
    if job.get("status") != "completed" or job.get("conclusion") != "success"
]
if missing or failed:
    raise SystemExit(
        f"GitHub Actions run {run_id} is incomplete or unsuccessful: "
        f"missing={missing}, failed={failed}"
    )
PY

if git rev-parse -q --verify "refs/tags/$VERSION" >/dev/null; then
  echo "ERROR: tag $VERSION already exists locally." >&2
  exit 1
fi
if git ls-remote --exit-code --tags origin "refs/tags/$VERSION" >/dev/null 2>&1; then
  echo "ERROR: tag $VERSION already exists on origin." >&2
  exit 1
fi
if [[ "$HAS_GITEA" == "1" ]] && git ls-remote --exit-code --tags gitea "refs/tags/$VERSION" >/dev/null 2>&1; then
  echo "ERROR: tag $VERSION already exists on gitea." >&2
  exit 1
fi

git tag -a "$VERSION" -m "Release $VERSION" "$HEAD_SHA"
git push origin "$VERSION"
if [[ "$HAS_GITEA" == "1" ]]; then
  git push gitea "$VERSION"
fi
echo "Release tag $VERSION published for verified commit $HEAD_SHA."
