"""Standalone behavioral smoke runner and report generator for MTS-002–008."""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import platform
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

STAND_DIR = Path(__file__).resolve().parent
REPO_ROOT = STAND_DIR.parent
SITE_DIR = STAND_DIR / "site"

if str(STAND_DIR) not in sys.path:
    sys.path.insert(0, str(STAND_DIR))

from fixtures import (
    dm_message_created,
    group_message_created,
    message_callback,
    redact_secrets,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _git_sha(path: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=False, timeout=5,
        )
        return proc.stdout.strip() if proc.returncode == 0 else "unknown"
    except Exception:  # noqa: BLE001 — git may be absent in minimal guests
        return "unknown"


def _core_info() -> dict[str, str]:
    version = "unknown"
    sha = "unknown"
    with contextlib.suppress(Exception):
        import importlib.metadata

        version = importlib.metadata.version("hermes-agent")
    with contextlib.suppress(Exception):
        import hermes_cli

        core_root = Path(hermes_cli.__file__).resolve().parent.parent
        if (core_root / ".git").exists():
            sha = _git_sha(core_root)
    return {"version": version, "sha": sha}


async def _wait_for_file(path: Path, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        await asyncio.sleep(0.05)
    raise TimeoutError(f"Timed out waiting for ready file {path}")


async def _wait_until(predicate, *, timeout: float = 10.0, interval: float = 0.05, desc: str = "condition"):
    deadline = time.monotonic() + timeout
    last_val = None
    while time.monotonic() < deadline:
        last_val = await predicate()
        if last_val:
            return last_val
        await asyncio.sleep(interval)
    raise TimeoutError(f"Timed out waiting for {desc} (last={last_val!r})")


def _stop_proc(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            proc.kill()
            proc.wait(timeout=3)


class StandClient:
    def __init__(self, client: httpx.AsyncClient, base_url: str, stand_key: str) -> None:
        self._client = client
        self.base_url = base_url
        self.headers = {"X-Stand-Key": stand_key}

    async def reset(self) -> None:
        r = await self._client.post(f"{self.base_url}/_stand/reset", headers=self.headers)
        r.raise_for_status()

    async def enqueue(self, *updates: dict[str, Any]) -> dict[str, Any]:
        r = await self._client.post(
            f"{self.base_url}/_stand/updates",
            headers=self.headers,
            json={"updates": list(updates)},
        )
        r.raise_for_status()
        return r.json()

    async def deliver_webhook(self, url: str, update: dict[str, Any], secret: str | None = None) -> dict[str, Any]:
        r = await self._client.post(
            f"{self.base_url}/_stand/deliver-webhook",
            headers=self.headers,
            json={"url": url, "update": update, "secret": secret},
        )
        r.raise_for_status()
        return r.json()

    async def add_fault(self, fault: dict[str, Any]) -> dict[str, Any]:
        r = await self._client.post(f"{self.base_url}/_stand/faults", headers=self.headers, json=fault)
        r.raise_for_status()
        return r.json()

    async def requests(self, *, method: str = "", path: str = "", kind: str = "") -> list[dict[str, Any]]:
        params = {k: v for k, v in (("method", method), ("path", path), ("kind", kind)) if v}
        r = await self._client.get(f"{self.base_url}/_stand/requests", headers=self.headers, params=params)
        r.raise_for_status()
        return r.json()["requests"]

    async def state(self) -> dict[str, Any]:
        r = await self._client.get(f"{self.base_url}/_stand/state", headers=self.headers)
        r.raise_for_status()
        return r.json()


async def _spawn_harness(
    *,
    python_exe: str,
    plugin_root: Path,
    tmp_dir: Path,
    name: str,
    sim_url: str,
    egress_log: Path,
    bot_token: str,
    stand_key: str,
    extra: dict[str, Any],
    env_overrides: dict[str, str] | None = None,
) -> tuple[subprocess.Popen, dict[str, Any]]:
    home = tmp_dir / f"home_{name}"
    home.mkdir(parents=True, exist_ok=True)
    ready_file = tmp_dir / f"ready_{name}.json"
    stderr_file = tmp_dir / f"stderr_{name}.log"
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("MAX_") and k not in {"PYTHONPATH", "HERMES_HOME"}
    }
    env.update({
        "HOME": str(home),
        "HERMES_HOME": str(home),
        "PYTHONDONTWRITEBYTECODE": "1",
        "HERMES_DISABLE_LAZY_INSTALLS": "1",
        "PYTHONPATH": str(SITE_DIR),
        "HERMES_MAX_STAND_URL": sim_url,
        "HERMES_MAX_STAND_EGRESS_LOG": str(egress_log),
    })
    if env_overrides:
        env.update(env_overrides)
    cmd = [
        python_exe,
        str(STAND_DIR / "adapter_harness.py"),
        "--plugin-root", str(plugin_root),
        "--bot-token", bot_token,
        "--stand-key", stand_key,
        "--ready-file", str(ready_file),
        "--extra-json", json.dumps(extra),
    ]
    err_fh = stderr_file.open("wb")
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=err_fh)  # noqa: ASYNC220 — spawns detached stand child
    try:
        info = await _wait_for_file(ready_file, timeout=25.0)
    except (TimeoutError, OSError, ValueError):
        _stop_proc(proc)
        err_fh.close()
        detail = stderr_file.read_text(encoding="utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"Harness {name!r} failed to start: {detail}") from None
    info["_err_fh"] = err_fh
    info["_stderr_file"] = stderr_file
    return proc, info


async def _harness_cmd(client: httpx.AsyncClient, url: str, stand_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    r = await client.post(f"{url}/_harness/cmd", headers={"X-Stand-Key": stand_key}, json=payload, timeout=20.0)
    r.raise_for_status()
    return r.json()


def _blocked_egress(egress_log: Path) -> list[dict[str, Any]]:
    if not egress_log.is_file():
        return []
    blocked: list[dict[str, Any]] = []
    for line in egress_log.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("action") == "blocked":
            blocked.append(row)
    return blocked


async def run_adapter_suite(
    *,
    python_exe: str,
    plugin_root: Path,
    inject_failure: str = "",
) -> dict[str, Any]:
    bot_token = f"stand-tok-{secrets.token_hex(8)}"
    webhook_secret = f"stand-wh-{secrets.token_hex(8)}"
    stand_key = f"stand-key-{secrets.token_hex(8)}"
    all_secrets = [bot_token, webhook_secret, stand_key]

    checks: list[dict[str, Any]] = []
    started_at = datetime.now(tz=UTC).isoformat()
    t0 = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="hermes-max-stand-") as raw_tmp:
        tmp_dir = Path(raw_tmp)
        egress_log = tmp_dir / "egress.jsonl"
        sim_ready = tmp_dir / "sim_ready.json"
        sim_err_fh = (tmp_dir / "sim_stderr.log").open("wb")
        sim_proc = subprocess.Popen(  # noqa: ASYNC220 — spawns detached simulator process
            [
                python_exe, str(STAND_DIR / "max_simulator.py"),
                "--host", "127.0.0.1", "--port", "0",
                "--bot-token", bot_token,
                "--stand-key", stand_key,
                "--poll-wait-cap", "0.15",
                "--ready-file", str(sim_ready),
            ],
            stdout=subprocess.DEVNULL,
            stderr=sim_err_fh,
        )
        harness_procs: list[tuple[subprocess.Popen, Any]] = []

        async def _record(check_id: str, title: str, coro_fn) -> None:
            cs = time.monotonic()
            try:
                if inject_failure == check_id:
                    raise AssertionError(f"Injected failure for {check_id}")
                evidence = await coro_fn()
                checks.append({
                    "id": check_id,
                    "title": title,
                    "status": "pass",
                    "duration_s": round(time.monotonic() - cs, 3),
                    "evidence": evidence,
                })
            except Exception as exc:  # noqa: BLE001 — record exact failure per MTS ID
                checks.append({
                    "id": check_id,
                    "title": title,
                    "status": "fail",
                    "duration_s": round(time.monotonic() - cs, 3),
                    "error": f"{type(exc).__name__}: {exc}",
                })

        try:
            sim_info = await _wait_for_file(sim_ready, timeout=15.0)
            sim_url = sim_info["url"]

            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
                stand = StandClient(client, sim_url, stand_key)

                # Seed a stale subscription so MTS-002 verifies cleanup on polling connect
                stale_url = "https://stale.example.invalid/hook"
                r_seed = await client.post(
                    f"{sim_url}/subscriptions",
                    headers={"Authorization": bot_token},
                    json={"url": stale_url, "update_types": ["message_created"]},
                )
                assert r_seed.status_code == 200

                # Start primary polling harness
                poll_proc, poll_info = await _spawn_harness(
                    python_exe=python_exe,
                    plugin_root=plugin_root,
                    tmp_dir=tmp_dir,
                    name="poll",
                    sim_url=sim_url,
                    egress_log=egress_log,
                    bot_token=bot_token,
                    stand_key=stand_key,
                    extra={
                        "allowed_users": ["42", "99"],
                        "cross_session": True,
                        "cross_session_users": ["42"],
                        "group_policy": "open",
                        "status_panel": False,
                    },
                )
                harness_procs.append((poll_proc, poll_info["_err_fh"]))
                poll_url = poll_info["url"]

                # MTS-002: connect, /me, /me/commands, stale subscription cleanup, zero blocked egress
                async def _check_mts_002():
                    assert poll_info["connected"] is True, "polling adapter failed to connect"
                    me_reqs = await stand.requests(method="GET", path="/me")
                    assert me_reqs and me_reqs[0]["auth_valid"] is True
                    cmd_reqs = await stand.requests(method="PATCH", path="/me/commands")
                    assert cmd_reqs and len(cmd_reqs[-1]["body"]["commands"]) >= 25
                    del_subs = await stand.requests(method="DELETE", path="/subscriptions")
                    assert any(r["query"].get("url") == stale_url for r in del_subs)
                    assert _blocked_egress(egress_log) == []
                    return {
                        "connected": True,
                        "commands_registered": len(cmd_reqs[-1]["body"]["commands"]),
                        "stale_sub_deleted": True,
                        "blocked_egress": 0,
                    }

                await _record("MTS-002", "Loopback connection & isolation", _check_mts_002)

                # MTS-003: polling round-trip, single delivery, marker progression (no replay)
                async def _check_mts_003():
                    tag = f"poll-{secrets.token_hex(4)}"
                    await stand.enqueue(dm_message_created(f"hello {tag}", mid=f"mid-{tag}", user_id=42))

                    async def _got_reply():
                        st = await stand.state()
                        matches = [
                            m for m in st["messages"].values()
                            if f"stand-echo: hello {tag}" in str(m["body"].get("text") or "")
                        ]
                        return matches if matches else None

                    matches = await _wait_until(_got_reply, timeout=8.0, desc="polling echo reply")
                    assert len(matches) == 1
                    assert matches[0]["params"].get("user_id") == "42"
                    # Wait for another poll cycle and ensure no duplicate reply
                    await asyncio.sleep(0.4)
                    st = await stand.state()
                    again = [
                        m for m in st["messages"].values()
                        if f"stand-echo: hello {tag}" in str(m["body"].get("text") or "")
                    ]
                    assert len(again) == 1, f"expected 1 reply, got {len(again)}"
                    return {"tag": tag, "reply_mid": matches[0]["mid"], "replies": len(again)}

                await _record("MTS-003", "Polling single delivery & marker progression", _check_mts_003)

                # MTS-004: webhook mode with valid & invalid secrets
                async def _check_mts_004():
                    wh_port = _free_port()
                    wh_url = f"http://127.0.0.1:{wh_port}/max/webhook"
                    wh_proc, wh_info = await _spawn_harness(
                        python_exe=python_exe,
                        plugin_root=plugin_root,
                        tmp_dir=tmp_dir,
                        name="webhook",
                        sim_url=sim_url,
                        egress_log=egress_log,
                        bot_token=bot_token,
                        stand_key=stand_key,
                        extra={
                            "host": "127.0.0.1",
                            "port": wh_port,
                            "path": "/max/webhook",
                            "webhook_url": wh_url,
                            "webhook_secret": webhook_secret,
                            "allowed_users": ["42"],
                            "status_panel": False,
                        },
                    )
                    harness_procs.append((wh_proc, wh_info["_err_fh"]))
                    try:
                        assert wh_info["connected"] is True, "webhook adapter failed to connect"
                        bad_tag = f"wh-bad-{secrets.token_hex(4)}"
                        bad_res = await stand.deliver_webhook(
                            wh_url,
                            dm_message_created(f"secret {bad_tag}", mid=f"mid-{bad_tag}", user_id=42),
                            secret="wrong-secret-value",
                        )
                        assert bad_res["status"] in (401, 403), f"expected 401/403, got {bad_res}"

                        ok_tag = f"wh-ok-{secrets.token_hex(4)}"
                        ok_res = await stand.deliver_webhook(
                            wh_url,
                            dm_message_created(f"secret {ok_tag}", mid=f"mid-{ok_tag}", user_id=42),
                            secret=webhook_secret,
                        )
                        assert ok_res["status"] == 200, f"expected 200, got {ok_res}"

                        async def _got_ok():
                            st = await stand.state()
                            hits = [
                                m for m in st["messages"].values()
                                if f"stand-echo: secret {ok_tag}" in str(m["body"].get("text") or "")
                            ]
                            return hits if hits else None

                        hits = await _wait_until(_got_ok, timeout=8.0, desc="webhook echo reply")
                        assert len(hits) == 1
                        st = await stand.state()
                        bad_hits = [
                            m for m in st["messages"].values()
                            if bad_tag in str(m["body"].get("text") or "")
                        ]
                        assert bad_hits == []
                        return {"invalid_status": bad_res["status"], "valid_status": ok_res["status"], "reply_mid": hits[0]["mid"]}
                    finally:
                        _stop_proc(wh_proc)

                await _record("MTS-004", "Webhook valid & invalid secret handling", _check_mts_004)

                # MTS-005: owner vs foreign command & callback (/maxsettings)
                async def _check_mts_005():
                    await _harness_cmd(client, poll_url, stand_key, {"op": "set_max_table_image", "value": False})
                    # Owner opens /maxsettings in group -777
                    await stand.enqueue(group_message_created("/maxsettings", mid="mid-cfg-cmd", user_id=42, chat_id=-777))

                    async def _got_panel():
                        st = await stand.state()
                        for m in st["messages"].values():
                            if "Настройки MAX" in str(m["body"].get("text") or ""):
                                return m
                        return None

                    panel = await _wait_until(_got_panel, timeout=8.0, desc="/maxsettings panel")
                    panel_mid = panel["mid"]
                    buttons = panel["body"]["attachments"][0]["payload"]["buttons"]
                    toggle_payload = buttons[0][0]["payload"]
                    assert toggle_payload.endswith(":table_image")

                    # Foreign user 99 taps toggle -> must be ignored
                    puts_before = len(await stand.requests(method="PUT", path="/messages"))
                    await stand.enqueue(message_callback(toggle_payload, user_id=99, mid=panel_mid, chat_id=-777))
                    await asyncio.sleep(0.35)
                    st_foreign = await _harness_cmd(client, poll_url, stand_key, {"op": "status"})
                    assert st_foreign["table_as_image"] is False
                    assert len(await stand.requests(method="PUT", path="/messages")) == puts_before

                    # Owner 42 taps toggle -> PUT /messages?message_id=panel_mid
                    await stand.enqueue(message_callback(toggle_payload, user_id=42, mid=panel_mid, chat_id=-777))

                    async def _toggled():
                        s = await _harness_cmd(client, poll_url, stand_key, {"op": "status"})
                        return s["table_as_image"] is True

                    await _wait_until(_toggled, timeout=8.0, desc="owner toggle applied")
                    puts_after = await stand.requests(method="PUT", path="/messages")
                    assert any(r["query"].get("message_id") == panel_mid for r in puts_after)
                    return {"panel_mid": panel_mid, "foreign_blocked": True, "owner_toggled": True}

                await _record("MTS-005", "Owner vs foreign command & callback", _check_mts_005)

                # MTS-006: send, edit, two-step upload (no auth leak), SSRF rejection
                async def _check_mts_006():
                    sent = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "send", "chat_id": "user:42", "text": "initial text",
                    })
                    assert sent["success"] is True and sent["message_id"]
                    edited = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "edit", "chat_id": "user:42", "message_id": sent["message_id"], "text": "edited text",
                    })
                    assert edited["success"] is True
                    st = await stand.state()
                    assert st["messages"][sent["message_id"]]["body"]["text"] == "edited text"

                    sample_bytes = b"hello-max-test-stand-attachment-payload\n" * 16
                    sample_sha = hashlib.sha256(sample_bytes).hexdigest()
                    doc_path = tmp_dir / "report.txt"
                    doc_path.write_bytes(sample_bytes)
                    doc_res = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "send_document", "chat_id": "user:42", "path": str(doc_path), "caption": "doc caption",
                    })
                    assert doc_res["success"] is True, f"send_document failed: {doc_res}"
                    st = await stand.state()
                    uploaded = [u for u in st["uploads"].values() if u.get("uploaded")]
                    assert len(uploaded) == 1
                    assert uploaded[0]["sha256"] == sample_sha
                    assert uploaded[0]["has_auth"] is False, "Authorization header leaked to CDN upload!"

                    # Deliberately disallowed upload host must be rejected by production SSRF guard BEFORE transport
                    await stand.add_fault({
                        "method": "POST", "path": "/uploads",
                        "upload_url_override": "https://evil.example.com/upload",
                        "count": 1,
                    })
                    evil_res = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "send_document", "chat_id": "user:42", "path": str(doc_path),
                    })
                    assert evil_res["success"] is False, "disallowed upload host was not rejected"
                    assert _blocked_egress(egress_log) == [], "disallowed host reached transport instead of SSRF guard"
                    return {
                        "edited_mid": sent["message_id"],
                        "upload_sha256": sample_sha[:16],
                        "cdn_auth_leaked": False,
                        "evil_host_rejected": True,
                    }

                await _record("MTS-006", "Send, edit, upload & media SSRF guard", _check_mts_006)

                # MTS-007: 401 on /me, 429 on /updates recovery, 500 & soft-error on /messages
                async def _check_mts_007():
                    # 401 on /me -> connect fails cleanly
                    bad_proc, bad_info = await _spawn_harness(
                        python_exe=python_exe,
                        plugin_root=plugin_root,
                        tmp_dir=tmp_dir,
                        name="bad_auth",
                        sim_url=sim_url,
                        egress_log=egress_log,
                        bot_token="wrong-token-401",
                        stand_key=stand_key,
                        extra={"allowed_users": ["42"], "status_panel": False},
                    )
                    harness_procs.append((bad_proc, bad_info["_err_fh"]))
                    _stop_proc(bad_proc)
                    assert bad_info["connected"] is False, "expected connect()=False on 401"

                    # 500 on POST /messages
                    await stand.add_fault({"method": "POST", "path": "/messages", "status": 500, "count": 1})
                    r500 = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "send", "chat_id": "user:42", "text": "expect-500",
                    })
                    assert r500["success"] is False

                    # Soft error (HTTP 200 + success: false) on POST /messages
                    await stand.add_fault({
                        "method": "POST", "path": "/messages",
                        "soft_error": {"success": False, "code": "proto.payload", "message": "bad"},
                        "count": 1,
                    })
                    rsoft = await _harness_cmd(client, poll_url, stand_key, {
                        "op": "send", "chat_id": "user:42", "text": "expect-soft",
                    })
                    assert rsoft["success"] is False

                    # 429 on GET /updates -> polling recovers and delivers next message
                    await stand.add_fault({
                        "method": "GET", "path": "/updates",
                        "status": 429, "headers": {"Retry-After": "0.05"}, "count": 1,
                    })
                    rec_tag = f"rec-{secrets.token_hex(4)}"
                    await stand.enqueue(dm_message_created(f"after429 {rec_tag}", mid=f"mid-{rec_tag}", user_id=42))

                    async def _recovered():
                        st = await stand.state()
                        return any(f"stand-echo: after429 {rec_tag}" in str(m["body"].get("text") or "") for m in st["messages"].values())

                    await _wait_until(_recovered, timeout=8.0, desc="recovery after 429")
                    return {"auth_401_rejected": True, "http_500_handled": True, "soft_error_handled": True, "recovered_after_429": True}

                await _record("MTS-007", "Fault injection (401/429/500/soft-error)", _check_mts_007)

                # Stop primary harness cleanly
                with contextlib.suppress(Exception):
                    await _harness_cmd(client, poll_url, stand_key, {"op": "stop"})
        finally:
            for proc, fh in harness_procs:
                _stop_proc(proc)
                with contextlib.suppress(Exception):
                    fh.close()
            _stop_proc(sim_proc)
            sim_err_fh.close()

    overall_ok = all(c["status"] == "pass" for c in checks) and len(checks) == 6
    report = {
        "schema": "hermes-max-test-stand/v1",
        "mode": "adapter",
        "started_at": started_at,
        "duration_s": round(time.monotonic() - t0, 3),
        "ok": overall_ok,
        "plugin": {"root": str(plugin_root), "sha": _git_sha(plugin_root)},
        "core": _core_info(),
        "runtime": {"python": platform.python_version(), "platform": platform.platform()},
        "checks": checks,
    }
    return redact_secrets(report, all_secrets)


def render_markdown(report: dict[str, Any]) -> str:
    status_badge = "PASS" if report.get("ok") else "FAIL"
    lines = [
        f"# MAX Deployment Test Stand Report — {status_badge}",
        "",
        f"- **Mode:** `{report.get('mode')}`",
        f"- **Started:** `{report.get('started_at')}` (`{report.get('duration_s')}s`)",
        f"- **Plugin SHA:** `{report.get('plugin', {}).get('sha')}`",
        f"- **Core:** `{report.get('core', {}).get('version')}` (`{report.get('core', {}).get('sha')}`)",
        f"- **Runtime:** Python `{report.get('runtime', {}).get('python')}` on `{report.get('runtime', {}).get('platform')}`",
        "",
        "| ID | Check | Status | Duration | Details |",
        "|---|---|---|---|---|",
    ]
    for chk in report.get("checks", []):
        detail = json.dumps(chk["evidence"], ensure_ascii=False) if chk["status"] == "pass" else chk.get("error", "")
        icon = "PASS" if chk["status"] == "pass" else "FAIL"
        lines.append(f"| `{chk['id']}` | {chk['title']} | **{icon}** | {chk['duration_s']}s | `{detail}` |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run MAX deployment test stand smoke checks")
    parser.add_argument("--mode", choices=["adapter"], default="adapter")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--plugin-root", default=str(REPO_ROOT))
    parser.add_argument("--json-out", default="")
    parser.add_argument("--md-out", default="")
    parser.add_argument("--inject-failure", default="", help="Force a check ID (e.g. MTS-003) to fail for MTS-008 verification")
    args = parser.parse_args()

    report = asyncio.run(run_adapter_suite(
        python_exe=args.python,
        plugin_root=Path(args.plugin_root).resolve(),
        inject_failure=args.inject_failure,
    ))
    md = render_markdown(report)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.md_out:
        out = Path(args.md_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
    print(md)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
