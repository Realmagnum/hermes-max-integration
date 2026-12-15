"""Guard the release script's fail-closed ordering (RC-2.10 release gate)."""

from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[1] / "scripts" / "release.sh").read_text(
    encoding="utf-8"
)


def test_release_script_requires_a_successful_github_ci_run_for_exact_head() -> None:
    assert 'CI_RUN_ID="$2"' in SCRIPT
    assert 'GITHUB_TOKEN:?Set GITHUB_TOKEN' in SCRIPT
    assert 'actions/runs/$CI_RUN_ID' in SCRIPT
    assert 'run_sha != expected_sha' in SCRIPT
    assert 'required = (' in SCRIPT
    for job in ("test-minimum-core", "test", "test-current-core", "Native upload portability", "security", "dependency-audit"):
        assert f'"{job}"' in SCRIPT
    assert "if missing or failed:" in SCRIPT
    assert "git fetch --quiet origin main --tags" in SCRIPT


def test_release_script_keeps_token_out_of_argv_and_publishes_origin_first() -> None:
    assert "--config -" in SCRIPT
    assert '-H "$AUTH_HEADER"' not in SCRIPT
    assert "GITEA_TOKEN" not in SCRIPT
    assert 'git push origin "$VERSION"' in SCRIPT
    assert SCRIPT.index('git push origin "$VERSION"') < SCRIPT.index('git push gitea "$VERSION"')
    assert "if [[ \"$HAS_GITEA\" == \"1\" ]]; then" in SCRIPT


def test_release_script_validates_committed_release_material_before_tagging() -> None:
    assert "python scripts/check-doc-claims.py" in SCRIPT
    assert "python scripts/check-config-reference.py" in SCRIPT
    assert "python scripts/check-ru-en-parity.py" in SCRIPT
    assert "git cliff" not in SCRIPT
    assert SCRIPT.index("if missing or failed:") < SCRIPT.index('git tag -a "$VERSION"')
