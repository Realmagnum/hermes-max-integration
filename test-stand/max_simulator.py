"""Standalone stateful, loopback-only MAX Bot API + CDN simulator (MTS-002–007).

Can be used either programmatically (``MaxSimulator``) or as a CLI subprocess:
    python test-stand/max_simulator.py --port 0 --bot-token tok --stand-key key --ready-file ready.json
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import ipaddress
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

BOT_USER_ID = 12345
BOT_USERNAME = "max_stand_bot"
BOT_NAME = "MAX Stand Bot"


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    clean = host.strip().lower().strip("[]")
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


class MaxSimulator:
    """In-memory stateful MAX Bot API simulator bound strictly to loopback."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        bot_token: str = "stand-bot-token",
        stand_key: str | None = None,
        poll_wait_cap: float = 0.25,
    ) -> None:
        if not _is_loopback_host(host):
            raise ValueError(f"MaxSimulator must bind to a loopback host, got {host!r}")
        self.host = host
        self.port = int(port)
        self.bot_token = str(bot_token)
        self.stand_key = str(stand_key) if stand_key is not None else secrets.token_urlsafe(24)
        self.poll_wait_cap = max(0.01, float(poll_wait_cap))

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.bound_port: int = 0
        self._update_event = asyncio.Event()
        self.reset()

    def reset(self) -> None:
        self._msg_seq = 0
        self._update_seq = 0
        self._upload_seq = 0
        self.messages: dict[str, dict[str, Any]] = {}
        self.deleted_messages: list[str] = []
        self.subscriptions: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.pins: dict[str, str] = {}
        self.answers: list[dict[str, Any]] = []
        self.uploads: dict[str, dict[str, Any]] = {}
        self.actions: list[dict[str, Any]] = []
        self.updates: list[tuple[int, dict[str, Any]]] = []
        self.requests: list[dict[str, Any]] = []
        self.faults: list[dict[str, Any]] = []
        self.chats: dict[str, dict[str, Any]] = {}
        self._update_event.clear()

    @property
    def base_url(self) -> str:
        port = self.bound_port or self.port
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{port}"

    def build_app(self) -> web.Application:
        app = web.Application(client_max_size=100 * 1024 * 1024)
        # Control API (X-Stand-Key required)
        app.router.add_get("/_stand/health", self._ctrl_health)
        app.router.add_post("/_stand/reset", self._ctrl_reset)
        app.router.add_post("/_stand/updates", self._ctrl_enqueue_updates)
        app.router.add_post("/_stand/deliver-webhook", self._ctrl_deliver_webhook)
        app.router.add_get("/_stand/requests", self._ctrl_requests)
        app.router.add_get("/_stand/state", self._ctrl_state)
        app.router.add_post("/_stand/faults", self._ctrl_add_fault)

        # Simulated CDN upload endpoint (rewritten from upload.max.ru)
        app.router.add_post("/cdn-upload/{tail:.*}", self._handle_cdn_upload)

        # MAX Bot API endpoints (Authorization: <bot_token> required)
        app.router.add_get("/me", self._handle_me)
        app.router.add_patch("/me/commands", self._handle_patch_commands)
        app.router.add_get("/subscriptions", self._handle_get_subscriptions)
        app.router.add_post("/subscriptions", self._handle_post_subscriptions)
        app.router.add_delete("/subscriptions", self._handle_delete_subscriptions)
        app.router.add_get("/updates", self._handle_updates)
        app.router.add_post("/messages", self._handle_post_messages)
        app.router.add_put("/messages", self._handle_put_messages)
        app.router.add_delete("/messages", self._handle_delete_messages)
        app.router.add_post("/answers", self._handle_post_answers)
        app.router.add_post("/uploads", self._handle_post_uploads)
        app.router.add_get("/chats/{chat_id}", self._handle_get_chat)
        app.router.add_post("/chats/{chat_id}/actions", self._handle_chat_action)
        app.router.add_put("/chats/{chat_id}/pin", self._handle_chat_pin)
        return app

    async def start(self) -> str:
        app = self.build_app()
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        sockets = self._site._server.sockets if self._site._server else []
        self.bound_port = int(sockets[0].getsockname()[1]) if sockets else self.port
        return self.base_url

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None

    # ── Helpers ──────────────────────────────────────────────────────────

    def _check_stand_key(self, request: web.Request) -> bool:
        return request.headers.get("X-Stand-Key", "") == self.stand_key

    def _require_control(self, request: web.Request) -> web.Response | None:
        if not self._check_stand_key(request):
            return web.json_response({"error": "forbidden"}, status=403)
        return None

    def _record_request(
        self,
        request: web.Request,
        *,
        body: Any,
        status: int,
        kind: str = "api",
    ) -> None:
        auth = request.headers.get("Authorization")
        self.requests.append({
            "kind": kind,
            "method": request.method,
            "path": request.path,
            "query": dict(request.query),
            "has_auth": auth is not None,
            "auth_valid": auth == self.bot_token if auth is not None else False,
            "authorization": "<redacted>" if auth is not None else None,
            "body": body,
            "status": status,
            "ts": time.time(),
        })

    async def _pop_matching_fault(self, method: str, path: str) -> dict[str, Any] | None:
        for idx, fault in enumerate(self.faults):
            f_method = str(fault.get("method") or "*").upper()
            f_path = str(fault.get("path") or "")
            f_prefix = str(fault.get("path_prefix") or "")
            if f_method not in {"*", method.upper()}:
                continue
            if f_path and path != f_path:
                continue
            if f_prefix and not path.startswith(f_prefix):
                continue
            count = int(fault.get("count", 1))
            if count > 1:
                fault["count"] = count - 1
            else:
                self.faults.pop(idx)
            delay_ms = int(fault.get("delay_ms") or 0)
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)
            return fault
        return None

    async def _read_json(self, request: web.Request) -> Any:
        raw = await request.read()
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            return {"_raw_len": len(raw)}

    async def _auth_and_fault(
        self, request: web.Request, *, body: Any = None,
    ) -> tuple[web.Response | None, dict[str, Any] | None]:
        auth = request.headers.get("Authorization", "")
        if auth != self.bot_token:
            resp = web.json_response(
                {"code": "verify.token", "message": "Invalid access token"}, status=401,
            )
            self._record_request(request, body=body, status=401)
            return resp, None
        fault = await self._pop_matching_fault(request.method, request.path)
        if fault is None:
            return None, None
        if "soft_error" in fault:
            payload = dict(fault["soft_error"])
            payload.setdefault("success", False)
            self._record_request(request, body=body, status=200)
            return web.json_response(payload, status=200), fault
        if "status" in fault:
            status = int(fault["status"])
            headers = {str(k): str(v) for k, v in (fault.get("headers") or {}).items()}
            payload = fault.get("body", {"code": f"injected.{status}", "message": "Injected fault"})
            self._record_request(request, body=body, status=status)
            return web.json_response(payload, status=status, headers=headers), fault
        return None, fault

    # ── Control API ──────────────────────────────────────────────────────

    async def _ctrl_health(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        return web.json_response({
            "ok": True,
            "base_url": self.base_url,
            "updates_total": len(self.updates),
            "requests_total": len(self.requests),
        })

    async def _ctrl_reset(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        self.reset()
        return web.json_response({"ok": True})

    def enqueue_update(self, update: dict[str, Any]) -> int:
        self._update_seq += 1
        self.updates.append((self._update_seq, dict(update)))
        self._update_event.set()
        return self._update_seq

    async def _ctrl_enqueue_updates(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        payload = await self._read_json(request)
        items = payload if isinstance(payload, list) else (payload.get("updates") if isinstance(payload, dict) and "updates" in payload else [payload])
        seqs = [self.enqueue_update(item) for item in items if isinstance(item, dict)]
        return web.json_response({"ok": True, "seqs": seqs, "marker": self._update_seq})

    async def _ctrl_deliver_webhook(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        payload = await self._read_json(request)
        if not isinstance(payload, dict):
            return web.json_response({"error": "invalid payload"}, status=400)
        target_url = str(payload.get("url") or "").strip()
        if not target_url and self.subscriptions:
            target_url = str(self.subscriptions[-1].get("url") or "")
        parsed = urlsplit(target_url)
        if not _is_loopback_host(parsed.hostname):
            return web.json_response({"error": "webhook target must be loopback"}, status=400)
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if "secret" in payload and payload["secret"] is not None:
            headers["X-Max-Bot-Api-Secret"] = str(payload["secret"])
        update = payload.get("update", {})
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session,
            session.post(target_url, json=update, headers=headers) as resp,
        ):
            text = await resp.text()
            return web.json_response({"status": resp.status, "body": text[:2000]})

    async def _ctrl_requests(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        method = request.query.get("method", "").upper()
        path = request.query.get("path", "")
        kind = request.query.get("kind", "")
        items = self.requests
        if method:
            items = [r for r in items if r["method"] == method]
        if path:
            items = [r for r in items if r["path"] == path]
        if kind:
            items = [r for r in items if r["kind"] == kind]
        return web.json_response({"requests": items})

    async def _ctrl_state(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        return web.json_response({
            "messages": self.messages,
            "deleted_messages": self.deleted_messages,
            "subscriptions": self.subscriptions,
            "commands": self.commands,
            "pins": self.pins,
            "answers": self.answers,
            "uploads": self.uploads,
            "actions": self.actions,
            "marker": self._update_seq,
            "updates_total": len(self.updates),
            "faults_remaining": len(self.faults),
        })

    async def _ctrl_add_fault(self, request: web.Request) -> web.Response:
        if (err := self._require_control(request)) is not None:
            return err
        payload = await self._read_json(request)
        if not isinstance(payload, dict):
            return web.json_response({"error": "invalid fault"}, status=400)
        self.faults.append(dict(payload))
        return web.json_response({"ok": True, "faults_remaining": len(self.faults)})

    # ── MAX Bot API ──────────────────────────────────────────────────────

    async def _handle_me(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        self._record_request(request, body=None, status=200)
        return web.json_response({
            "user_id": BOT_USER_ID,
            "first_name": BOT_NAME,
            "name": BOT_NAME,
            "username": BOT_USERNAME,
            "is_bot": True,
            "commands": self.commands,
        })

    async def _handle_patch_commands(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        if isinstance(body, dict) and isinstance(body.get("commands"), list):
            self.commands = list(body["commands"])
        self._record_request(request, body=body, status=200)
        return web.json_response({"success": True})

    async def _handle_get_subscriptions(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        self._record_request(request, body=None, status=200)
        return web.json_response({"subscriptions": list(self.subscriptions)})

    async def _handle_post_subscriptions(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        url = str((body or {}).get("url") or "").strip() if isinstance(body, dict) else ""
        if not url:
            self._record_request(request, body=body, status=200)
            return web.json_response({"success": False, "message": "url is required"})
        entry = {
            "url": url,
            "update_types": list(body.get("update_types") or []),
            "time": int(time.time() * 1000),
            "has_secret": bool(body.get("secret")),
        }
        self.subscriptions = [s for s in self.subscriptions if s["url"] != url] + [entry]
        safe_body = {k: ("<redacted>" if k == "secret" else v) for k, v in body.items()}
        self._record_request(request, body=safe_body, status=200)
        return web.json_response({"success": True})

    async def _handle_delete_subscriptions(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        url = request.query.get("url", "")
        self.subscriptions = [s for s in self.subscriptions if s["url"] != url]
        self._record_request(request, body=None, status=200)
        return web.json_response({"success": True})

    async def _handle_updates(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        try:
            marker = int(request.query.get("marker", "0") or "0")
        except ValueError:
            marker = 0
        try:
            limit = max(1, min(1000, int(request.query.get("limit", "100") or "100")))
        except ValueError:
            limit = 100
        try:
            timeout = max(0.0, float(request.query.get("timeout", "0") or "0"))
        except ValueError:
            timeout = 0.0

        ready = [(seq, upd) for seq, upd in self.updates if seq > marker]
        if not ready and timeout > 0:
            self._update_event.clear()
            try:
                await asyncio.wait_for(self._update_event.wait(), timeout=min(timeout, self.poll_wait_cap))
            except TimeoutError:
                pass
            ready = [(seq, upd) for seq, upd in self.updates if seq > marker]

        batch = ready[:limit]
        next_marker = batch[-1][0] if batch else marker
        self._record_request(request, body=None, status=200)
        return web.json_response({
            "updates": [upd for _, upd in batch],
            "marker": next_marker if next_marker else None,
        })

    async def _handle_post_messages(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        self._msg_seq += 1
        mid = f"mid-sim-{self._msg_seq}"
        ts = int(time.time() * 1000)
        recipient: dict[str, Any] = {}
        if "user_id" in request.query:
            recipient["user_id"] = request.query["user_id"]
            recipient["chat_type"] = "dialog"
        if "chat_id" in request.query:
            recipient["chat_id"] = request.query["chat_id"]
            recipient.setdefault("chat_type", "chat")
        record = {
            "mid": mid,
            "seq": self._msg_seq,
            "params": dict(request.query),
            "body": body if isinstance(body, dict) else {},
            "recipient": recipient,
            "timestamp": ts,
            "edits": 0,
        }
        self.messages[mid] = record
        self._record_request(request, body=body, status=200)
        return web.json_response({
            "message": {
                "recipient": recipient,
                "timestamp": ts,
                "body": {
                    "mid": mid,
                    "seq": self._msg_seq,
                    "text": str(record["body"].get("text") or ""),
                    "attachments": record["body"].get("attachments") or [],
                },
            }
        })

    async def _handle_put_messages(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        message_id = request.query.get("message_id", "")
        if not message_id or message_id not in self.messages:
            self._record_request(request, body=body, status=404)
            return web.json_response({"code": "message.not.found", "message": "Not found"}, status=404)
        rec = self.messages[message_id]
        if isinstance(body, dict):
            rec["body"] = {**rec["body"], **body}
        rec["edits"] = int(rec.get("edits", 0)) + 1
        self._record_request(request, body=body, status=200)
        return web.json_response({"success": True})

    async def _handle_delete_messages(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        message_id = request.query.get("message_id", "")
        self.messages.pop(message_id, None)
        if message_id:
            self.deleted_messages.append(message_id)
        self._record_request(request, body=None, status=200)
        return web.json_response({"success": True})

    async def _handle_post_answers(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        self.answers.append({
            "callback_id": request.query.get("callback_id", ""),
            "body": body,
            "ts": time.time(),
        })
        self._record_request(request, body=body, status=200)
        return web.json_response({"success": True})

    async def _handle_post_uploads(self, request: web.Request) -> web.Response:
        err, fault = await self._auth_and_fault(request)
        if err is not None:
            return err
        media_type = request.query.get("type", "file")
        self._upload_seq += 1
        upload_id = f"up-{self._upload_seq}"
        token = f"tok-{upload_id}"
        override_url = str((fault or {}).get("upload_url_override") or "").strip()
        upload_url = override_url or f"https://upload.max.ru/upload?id={upload_id}&type={media_type}"
        self.uploads[upload_id] = {
            "id": upload_id,
            "type": media_type,
            "token": token,
            "url": upload_url,
            "uploaded": False,
        }
        self._record_request(request, body={"type": media_type, "upload_id": upload_id}, status=200)
        resp_body: dict[str, Any] = {"url": upload_url}
        if media_type in ("audio", "video"):
            resp_body["token"] = token
        return web.json_response(resp_body)

    async def _handle_cdn_upload(self, request: web.Request) -> web.Response:
        upload_id = request.query.get("id", f"anon-{len(self.uploads) + 1}")
        media_type = request.query.get("type", "file")
        content_type = request.headers.get("Content-Type", "")
        has_auth = "Authorization" in request.headers

        file_bytes = b""
        filename = ""
        if content_type.startswith("multipart/"):
            reader = await request.multipart()
            while (part := await reader.next()) is not None:
                if part.filename:
                    filename = part.filename
                chunks: list[bytes] = []
                while chunk := await part.read_chunk(65536):
                    chunks.append(chunk)
                if chunks:
                    file_bytes = b"".join(chunks)
        else:
            file_bytes = await request.read()

        digest = hashlib.sha256(file_bytes).hexdigest()
        token = f"tok-{upload_id}"
        entry = self.uploads.setdefault(upload_id, {"id": upload_id, "type": media_type, "token": token})
        entry.update({
            "uploaded": True,
            "bytes": len(file_bytes),
            "sha256": digest,
            "filename": filename,
            "has_auth": has_auth,
        })
        self._record_request(
            request,
            body={"upload_id": upload_id, "bytes": len(file_bytes), "sha256": digest, "filename": filename},
            status=200,
            kind="cdn",
        )
        if media_type == "image":
            return web.json_response({"photos": {"default": {"token": token}}})
        return web.json_response({"token": token})

    async def _handle_get_chat(self, request: web.Request) -> web.Response:
        err, _ = await self._auth_and_fault(request)
        if err is not None:
            return err
        chat_id = request.match_info["chat_id"]
        info = self.chats.get(chat_id, {
            "chat_id": chat_id,
            "title": f"Chat {chat_id}",
            "type": "dialog" if str(chat_id).isdigit() else "chat",
        })
        self._record_request(request, body=None, status=200)
        return web.json_response(info)

    async def _handle_chat_action(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        self.actions.append({
            "chat_id": request.match_info["chat_id"],
            "action": (body or {}).get("action") if isinstance(body, dict) else None,
            "ts": time.time(),
        })
        self._record_request(request, body=body, status=200)
        return web.json_response({"success": True})

    async def _handle_chat_pin(self, request: web.Request) -> web.Response:
        body = await self._read_json(request)
        err, _ = await self._auth_and_fault(request, body=body)
        if err is not None:
            return err
        chat_id = request.match_info["chat_id"]
        mid = str((body or {}).get("message_id") or "") if isinstance(body, dict) else ""
        if mid:
            self.pins[chat_id] = mid
        self._record_request(request, body=body, status=200)
        return web.json_response({"success": True})


async def _run_cli(args: argparse.Namespace) -> None:
    sim = MaxSimulator(
        host=args.host,
        port=args.port,
        bot_token=args.bot_token,
        stand_key=args.stand_key,
        poll_wait_cap=args.poll_wait_cap,
    )
    url = await sim.start()
    if args.ready_file:
        path = Path(args.ready_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps({
            "url": url,
            "port": sim.bound_port,
            "stand_key": sim.stand_key,
        }), encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    else:
        print(json.dumps({"url": url, "port": sim.bound_port}), flush=True)
    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        await sim.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Loopback-only MAX Bot API simulator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--bot-token", default=os.environ.get("HERMES_STAND_BOT_TOKEN", "stand-bot-token"))
    parser.add_argument("--stand-key", default=os.environ.get("HERMES_STAND_KEY") or None)
    parser.add_argument("--poll-wait-cap", type=float, default=0.25)
    parser.add_argument("--ready-file", default="")
    args = parser.parse_args()
    try:
        asyncio.run(_run_cli(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
