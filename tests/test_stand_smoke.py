"""End-to-end subprocess verification of test-stand/run_smoke.py (MTS-002–008)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUN_SMOKE = REPO_ROOT / "test-stand" / "run_smoke.py"


def test_stand_smoke_passes_and_writes_redacted_reports(tmp_path):
    json_out = tmp_path / "smoke.json"
    md_out = tmp_path / "smoke.md"
    proc = subprocess.run(
        [sys.executable, str(RUN_SMOKE), "--json-out", str(json_out), "--md-out", str(md_out)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert report["schema"] == "hermes-max-test-stand/v1"
    ids = [c["id"] for c in report["checks"]]
    assert ids == [
        "MTS-002", "MTS-003", "MTS-004", "MTS-005", "MTS-006", "MTS-007",
        "MTS-009", "MTS-010", "MTS-011",
    ]
    assert all(c["status"] == "pass" for c in report["checks"])
    # No generated secrets leaked into reports
    raw_json = json_out.read_text(encoding="utf-8")
    raw_md = md_out.read_text(encoding="utf-8")
    for prefix in ("stand-tok-", "stand-wh-", "stand-key-"):
        assert prefix not in raw_json
        assert prefix not in raw_md


def test_stand_smoke_injected_failure_returns_nonzero(tmp_path):
    json_out = tmp_path / "fail.json"
    proc = subprocess.run(
        [sys.executable, str(RUN_SMOKE), "--inject-failure", "MTS-003", "--json-out", str(json_out)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 1
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["ok"] is False
    mts3 = next(c for c in report["checks"] if c["id"] == "MTS-003")
    assert mts3["status"] == "fail" and "Injected failure" in mts3["error"]
