"""Deterministic loopback-only OpenAI-compatible fake LLM server for gateway E2E."""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from aiohttp import web


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    clean = host.strip().lower().strip("[]")
    if clean == "localhost":
        return True
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return False


class FakeLLMServer:
    """Minimal `/v1/models` + `/v1/chat/completions` responder."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        stand_key: str | None = None,
        reply_prefix: str = "stand-echo:",
        model_id: str = "stand-fake-1",
    ) -> None:
        if not _is_loopback(host):
            raise ValueError(f"FakeLLMServer must bind to loopback, got {host!r}")
        self.host = host
        self.port = int(port)
        self.stand_key = str(stand_key) if stand_key is not None else secrets.token_urlsafe(16)
        self.reply_prefix = reply_prefix
        self.model_id = model_id
        self.bound_port = 0
        self.requests: list[dict[str, Any]] = []
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None

    @property
    def base_url(self) -> str:
        port = self.bound_port or self.port
        return f"http://{self.host}:{port}"

    def _extract_last_user_text(self, body: dict[str, Any]) -> str:
        messages = body.get("messages") or []
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                content = msg.get("content")
                if isinstance(content, str):
                    return content.strip()
                if isinstance(content, list):
                    parts = [
                        str(item.get("text") or "")
                        for item in content
                        if isinstance(item, dict) and item.get("type") == "text"
                    ]
                    return " ".join(p for p in parts if p).strip()
        return ""

    async def _handle_models(self, request: web.Request) -> web.Response:
        del request
        return web.json_response({
            "object": "list",
            "data": [{"id": self.model_id, "object": "model", "owned_by": "test-stand"}],
        })

    async def _handle_completions(self, request: web.Request) -> web.StreamResponse:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        self.requests.append({"ts": time.time(), "model": body.get("model"), "stream": bool(body.get("stream"))})
        user_text = self._extract_last_user_text(body)
        reply = f"{self.reply_prefix} {user_text}".strip() if user_text else self.reply_prefix
        cid = f"chatcmpl-stand-{len(self.requests)}"
        created = int(time.time())

        if body.get("stream"):
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(request)
            chunk = {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": self.model_id,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply}, "finish_reason": None}],
            }
            done = {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": self.model_id,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            await resp.write(f"data: {json.dumps(chunk)}\n\n".encode())
            await resp.write(f"data: {json.dumps(done)}\n\n".encode())
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp

        return web.json_response({
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": self.model_id,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
        })

    async def _handle_requests(self, request: web.Request) -> web.Response:
        if request.headers.get("X-Stand-Key", "") != self.stand_key:
            return web.json_response({"error": "forbidden"}, status=403)
        return web.json_response({"requests": self.requests})

    async def _handle_reset(self, request: web.Request) -> web.Response:
        if request.headers.get("X-Stand-Key", "") != self.stand_key:
            return web.json_response({"error": "forbidden"}, status=403)
        self.requests.clear()
        return web.json_response({"ok": True})

    async def start(self) -> str:
        app = web.Application()
        app.router.add_get("/v1/models", self._handle_models)
        app.router.add_post("/v1/chat/completions", self._handle_completions)
        app.router.add_get("/_llm/requests", self._handle_requests)
        app.router.add_post("/_llm/reset", self._handle_reset)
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


async def _run_cli(args: argparse.Namespace) -> None:
    srv = FakeLLMServer(
        host=args.host,
        port=args.port,
        stand_key=args.stand_key,
        reply_prefix=args.reply_prefix,
        model_id=args.model_id,
    )
    url = await srv.start()
    if args.ready_file:
        path = Path(args.ready_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps({"url": url, "port": srv.bound_port, "stand_key": srv.stand_key}), encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    else:
        print(json.dumps({"url": url, "port": srv.bound_port}), flush=True)
    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        await srv.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Loopback-only deterministic fake LLM server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18081)
    parser.add_argument("--stand-key", default=os.environ.get("HERMES_STAND_KEY") or None)
    parser.add_argument("--reply-prefix", default="stand-echo:")
    parser.add_argument("--model-id", default="stand-fake-1")
    parser.add_argument("--ready-file", default="")
    args = parser.parse_args()
    try:
        asyncio.run(_run_cli(args))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
