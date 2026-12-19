"""Isolated adapter subprocess harness driven by test-stand/run_smoke.py.

Must be invoked with ``test-stand/site`` on ``PYTHONPATH`` and ``HERMES_MAX_STAND_URL``
pointing to the loopback ``MaxSimulator``. Loads the unmodified plugin package and
exposes a tiny loopback JSON-RPC-like control endpoint for the smoke driver to
trigger outbound actions (send, edit, send_document, disconnect) while real polling
or webhook loops run continuously against the simulator.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiohttp import web


def _load_plugin_adapter(plugin_root: Path):
    import hermes_cli

    core_root = str(Path(hermes_cli.__file__).resolve().parent.parent)
    if core_root not in sys.path:
        sys.path.insert(0, core_root)
    importlib.import_module("tools.registry")

    namespace = "hermes_plugins_max_stand"
    spec = importlib.util.spec_from_file_location(
        namespace,
        plugin_root / "__init__.py",
        submodule_search_locations=[str(plugin_root)],
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load plugin package from {plugin_root}")
    pkg = importlib.util.module_from_spec(spec)
    pkg.__package__ = namespace
    pkg.__path__ = [str(plugin_root)]
    sys.modules[namespace] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module(f"{namespace}.adapter")


async def _run(args: argparse.Namespace) -> int:
    from gateway.config import PlatformConfig

    plugin_root = Path(args.plugin_root).resolve()
    adapter_mod = _load_plugin_adapter(plugin_root)
    # Speed up poll backoff only inside the isolated harness so fault tests finish quickly.
    adapter_mod._poll_backoff_delay = lambda attempt: min(0.05 * attempt, 0.2)
    adapter_mod._poll_status_delay = lambda headers, attempt: 0.05

    extra: dict[str, Any] = json.loads(args.extra_json)
    cfg = PlatformConfig(enabled=True, token=args.bot_token, extra={"token": args.bot_token, **extra})
    inst = adapter_mod.MaxAdapter(cfg)

    received_events: list[dict[str, Any]] = []

    async def _echo_handle_message(event: Any) -> None:
        text = str(getattr(event, "text", "") or "")
        chat_id = str(getattr(getattr(event, "source", None), "chat_id", "") or "")
        user_id = str(getattr(getattr(event, "source", None), "user_id", "") or "")
        mid = str(getattr(event, "message_id", "") or "")
        received_events.append({"chat_id": chat_id, "user_id": user_id, "text": text, "mid": mid})
        if chat_id and text:
            await inst.send(chat_id, f"stand-echo: {text}", reply_to=mid or None)

    inst.handle_message = _echo_handle_message  # type: ignore[method-assign]

    connected = await inst.connect()

    async def _handle_cmd(request: web.Request) -> web.Response:
        if request.headers.get("X-Stand-Key", "") != args.stand_key:
            return web.json_response({"error": "forbidden"}, status=403)
        payload = await request.json()
        op = payload.get("op")
        if op == "status":
            return web.json_response({
                "connected": connected,
                "running": bool(getattr(inst, "_running", False)),
                "table_as_image": bool(getattr(inst, "_table_as_image", False)),
                "table_layout": str(getattr(inst, "_table_layout", "")),
                "received_count": len(received_events),
                "received": received_events,
                "stats": dict(getattr(inst, "_stats", {})),
            })
        if op == "send":
            res = await inst.send(payload["chat_id"], payload["text"])
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "edit":
            res = await inst.edit_message(payload["chat_id"], payload["message_id"], payload["text"])
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "send_document":
            res = await inst.send_document(payload["chat_id"], payload["path"], caption=payload.get("caption"))
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "send_image_file":
            res = await inst.send_image_file(payload["chat_id"], payload["path"], caption=payload.get("caption"))
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "send_voice":
            res = await inst.send_voice(payload["chat_id"], payload["path"], caption=payload.get("caption"))
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "send_exec_approval":
            import tools.approval as approval_mod

            sk = str(payload["session_key"])
            entry = SimpleNamespace(event=threading.Event(), result=None, reason=None)
            with approval_mod._lock:
                approval_mod._gateway_queues.setdefault(sk, []).append(entry)
            prompt = SimpleNamespace(
                chat_id=payload["chat_id"],
                text=payload.get("text", "Approve command `echo hi`?"),
                session_key=sk,
                actions=[("Allow once", "once", "primary"), ("Deny", "deny", "danger")],
                choices=["once", "deny"],
                metadata={"user_id": str(payload["owner_user_id"])},
            )
            res = await inst._send_exec_approval_prompt(prompt)
            return web.json_response({"success": res.success, "message_id": res.message_id, "error": res.error})
        if op == "ensure_status_panel":
            ok = await inst.ensure_status_panel(
                payload["chat_id"],
                force=bool(payload.get("force", True)),
                repin=bool(payload.get("repin", False)),
                explicit=bool(payload.get("explicit", True)),
            )
            entry = inst._status_panels.get(payload["chat_id"])
            return web.json_response({"ok": ok, "entry": entry})
        if op == "set_max_table_image":
            inst._table_as_image = bool(payload["value"])
            return web.json_response({"ok": True})
        if op == "stop":
            asyncio.get_running_loop().call_later(0.05, stop_event.set)
            return web.json_response({"ok": True})
        return web.json_response({"error": f"unknown op {op!r}"}, status=400)

    app = web.Application()
    app.router.add_post("/_harness/cmd", _handle_cmd)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = int(site._server.sockets[0].getsockname()[1])

    ready_path = Path(args.ready_file)
    ready_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = ready_path.with_name(f"{ready_path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "connected": connected}), encoding="utf-8")
    os.replace(tmp, ready_path)

    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        with contextlib.suppress(Exception):
            await inst.disconnect()
        await runner.cleanup()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-root", required=True)
    parser.add_argument("--bot-token", required=True)
    parser.add_argument("--stand-key", required=True)
    parser.add_argument("--ready-file", required=True)
    parser.add_argument("--extra-json", default="{}")
    args = parser.parse_args()
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
