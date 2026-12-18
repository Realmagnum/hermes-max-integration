"""Unit tests for the standalone MaxSimulator and FakeLLMServer (MTS-002–007)."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import aiohttp
import httpx
import pytest

STAND_DIR = Path(__file__).resolve().parents[1] / "test-stand"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"stand_{name}", STAND_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_simulator_refuses_non_loopback_bind():
    sim_mod = _load("max_simulator")
    with pytest.raises(ValueError, match="loopback"):
        sim_mod.MaxSimulator(host="0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        sim_mod.MaxSimulator(host="192.168.1.5")


@pytest.mark.asyncio
async def test_simulator_endpoints_markers_auth_and_faults():
    sim_mod = _load("max_simulator")
    sim = sim_mod.MaxSimulator(bot_token="secret-bot-tok", stand_key="secret-stand-key", poll_wait_cap=0.05)
    url = await sim.start()
    auth = {"Authorization": "secret-bot-tok"}
    ctrl = {"X-Stand-Key": "secret-stand-key"}
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            # Auth fail-closed on API and control surface
            assert (await c.get(f"{url}/me")).status_code == 401
            assert (await c.get(f"{url}/_stand/health")).status_code == 403
            assert (await c.get(f"{url}/_stand/health", headers=ctrl)).json()["ok"] is True

            # /me and /me/commands
            me = (await c.get(f"{url}/me", headers=auth)).json()
            assert me["username"] == "max_stand_bot"
            assert (await c.patch(f"{url}/me/commands", headers=auth, json={"commands": [{"name": "start", "description": "s"}]})).status_code == 200

            # Subscriptions CRUD
            assert (await c.post(f"{url}/subscriptions", headers=auth, json={"url": "https://example.test/h", "secret": "s12345"})).json()["success"] is True
            subs = (await c.get(f"{url}/subscriptions", headers=auth)).json()["subscriptions"]
            assert len(subs) == 1 and subs[0]["has_secret"] is True
            assert (await c.delete(f"{url}/subscriptions", headers=auth, params={"url": "https://example.test/h"})).status_code == 200
            assert (await c.get(f"{url}/subscriptions", headers=auth)).json()["subscriptions"] == []

            # Marker-based updates (no replay)
            assert (await c.post(f"{url}/_stand/updates", headers=ctrl, json={"update_type": "message_created", "n": 1})).status_code == 200
            u1 = (await c.get(f"{url}/updates", headers=auth, params={"timeout": 1})).json()
            assert len(u1["updates"]) == 1 and u1["marker"] == 1
            u2 = (await c.get(f"{url}/updates", headers=auth, params={"marker": 1, "timeout": 0})).json()
            assert u2["updates"] == [] and u2["marker"] == 1

            # POST / PUT / DELETE /messages (query message_id)
            sent = (await c.post(f"{url}/messages", headers=auth, params={"user_id": "42"}, json={"text": "hi"})).json()
            mid = sent["message"]["body"]["mid"]
            assert (await c.put(f"{url}/messages", headers=auth, params={"message_id": mid}, json={"text": "edited"})).status_code == 200
            assert (await c.put(f"{url}/messages", headers=auth, params={"message_id": "missing"}, json={"text": "x"})).status_code == 404
            assert (await c.post(f"{url}/answers", headers=auth, params={"callback_id": "cb1"}, json={"message": {"text": "ok"}})).status_code == 200
            assert (await c.post(f"{url}/chats/42/actions", headers=auth, json={"action": "typing_on"})).status_code == 200
            assert (await c.put(f"{url}/chats/-777/pin", headers=auth, json={"message_id": mid})).status_code == 200
            assert (await c.get(f"{url}/chats/-777", headers=auth)).json()["chat_id"] == "-777"
            assert (await c.delete(f"{url}/messages", headers=auth, params={"message_id": mid})).status_code == 200

            # Two-step upload + CDN multipart
            up = (await c.post(f"{url}/uploads", headers=auth, params={"type": "image"})).json()
            assert up["url"].startswith("https://upload.max.ru/upload?")
            payload = b"\x89PNG\r\n\x1a\nfixture"
            async with aiohttp.ClientSession() as s:
                form = aiohttp.FormData()
                form.add_field("data", payload, filename="pic.png", content_type="image/png")
                query = up["url"].split("?", 1)[1]
                async with s.post(f"{url}/cdn-upload/upload?{query}", data=form) as r:
                    assert r.status == 200
                    body = await r.json()
                    assert body["photos"]["default"]["token"].startswith("tok-")

            st = (await c.get(f"{url}/_stand/state", headers=ctrl)).json()
            up_rec = next(iter(st["uploads"].values()))
            assert up_rec["sha256"] == hashlib.sha256(payload).hexdigest()
            assert up_rec["has_auth"] is False

            # Authorization header is always redacted in captured requests
            reqs_text = (await c.get(f"{url}/_stand/requests", headers=ctrl)).text
            assert "secret-bot-tok" not in reqs_text
            assert "s12345" not in reqs_text

            # Fault injection: 429 + soft_error
            await c.post(f"{url}/_stand/faults", headers=ctrl, json={"method": "GET", "path": "/me", "status": 429, "headers": {"Retry-After": "1"}})
            r429 = await c.get(f"{url}/me", headers=auth)
            assert r429.status_code == 429 and r429.headers["Retry-After"] == "1"
            assert (await c.get(f"{url}/me", headers=auth)).status_code == 200

            await c.post(f"{url}/_stand/faults", headers=ctrl, json={"method": "POST", "path": "/messages", "soft_error": {"code": "bad"}})
            rsoft = await c.post(f"{url}/messages", headers=auth, json={"text": "x"})
            assert rsoft.status_code == 200 and rsoft.json()["success"] is False

            # Reset clears state
            await c.post(f"{url}/_stand/reset", headers=ctrl)
            assert (await c.get(f"{url}/_stand/state", headers=ctrl)).json()["updates_total"] == 0
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_fake_llm_server_streaming_and_non_streaming():
    llm_mod = _load("fake_llm")
    srv = llm_mod.FakeLLMServer(stand_key="k", reply_prefix="echo:")
    url = await srv.start()
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            assert (await c.get(f"{url}/v1/models")).json()["data"][0]["id"] == "stand-fake-1"
            r = await c.post(f"{url}/v1/chat/completions", json={
                "model": "stand-fake-1",
                "messages": [{"role": "user", "content": "ping"}],
            })
            assert r.json()["choices"][0]["message"]["content"] == "echo: ping"

            rs = await c.post(f"{url}/v1/chat/completions", json={
                "model": "stand-fake-1",
                "stream": True,
                "messages": [{"role": "user", "content": "stream-ping"}],
            })
            assert "echo: stream-ping" in rs.text and "[DONE]" in rs.text
    finally:
        await srv.stop()
