from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .base import MaxBaseMixin, check_max_json_response

logger = logging.getLogger(__name__)

MAX_API_BASE = "https://platform-api2.max.ru"
MAX_MESSAGE_LENGTH = 4000

STATUS_PANEL_DEFAULT_INTERVAL = 60
STATUS_PANEL_MIN_INTERVAL = 10
STATUS_PANEL_MAX_INTERVAL = 86400
STATUS_PANEL_VALID_DM_MODES = ("anchor", "repost", "off")
STATUS_PANEL_REPOST_THRESHOLD = 8
STATUS_PANEL_ACTIVE_WINDOW = 900.0
STATUS_PANEL_REFRESH_COOLDOWN = 2.0
STATUS_PANEL_DEBOUNCE_SECONDS = 1.5
APPROVAL_PICKER_TTL_SECONDS = 300.0
CHOICE_PICKER_TTL_SECONDS = 300.0
_REASONING_EFFORT_VALUES = frozenset({
    "none", "off", "false", "disabled",
    "minimal", "low", "medium", "high", "xhigh", "max", "ultra",
})


def _clean_panel_text(value: object, limit: int = 48) -> str:
    """Collapse whitespace and strip markdown control characters."""
    text = " ".join(str(value or "").split())
    text = re.sub(r"[_*`\\\[\]]", "", text)
    if len(text) > limit:
        return text[: max(1, limit - 1)] + "…"
    return text


def _fmt_tokens(count: int) -> str:
    """Format a token count compactly (e.g. 64k, 1.2M, 850)."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{round(count / 1_000)}k"
    return str(max(0, count))


def _context_bar(used: int, total: int, width: int = 10) -> tuple[str, int]:
    """Return a compact progress bar and clamped percentage."""
    if total <= 0:
        return "░" * width, 0
    pct = max(0, min(100, round((used / total) * 100)))
    filled = max(0, min(width, round((pct / 100) * width)))
    return ("▓" * filled) + ("░" * (width - filled)), pct


class StatusPanelMixin(MaxBaseMixin):
    """Per-chat pinned/anchored session status panel with quick-action buttons.

    In group chats (`chat:<id>`), the panel is posted and pinned via
    `PUT /chats/{chatId}/pin` (`notify: false`), then edited in place.
    In DM chats (`user:<id>`), where MAX Bot API does not support pinning,
    the panel operates in `anchor` (edit in place), `repost` (re-drop after
    a message threshold), or `off` mode.
    """

    # ── State persistence ────────────────────────────────────────────────

    def _status_panel_state_path(self) -> Path:
        custom = getattr(self, "_status_panel_state_file", None)
        if custom is not None:
            return Path(custom)
        try:
            from hermes_constants import get_hermes_home

            home = Path(get_hermes_home())
        except Exception:  # noqa: BLE001 — fallback when running outside full Hermes env
            home = Path.home() / ".hermes"
        return home / "state" / "max_status_panels.json"

    def _init_status_panel_state(self) -> None:
        self._status_panels: dict[str, dict[str, Any]] = {}
        self._status_panel_locks: dict[str, asyncio.Lock] = {}
        self._status_panel_refresh_tasks: dict[str, asyncio.Task] = {}
        self._status_panel_loop_task: asyncio.Task | None = None
        self._status_panel_refresh_cooldowns: dict[str, float] = {}
        self._panel_approval_pickers: dict[str, dict[str, Any]] = {}
        self._choice_pickers: dict[str, dict[str, Any]] = {}
        self._panel_reasoning_overrides: dict[str, str] = {}
        self._status_panel_pin_warned: set[str] = set()
        self._load_status_panels()

    def _load_status_panels(self) -> None:
        path = self._status_panel_state_path()
        if not path.is_file():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("MAX: failed to load status panel state from %s: %s", path, exc)
            return
        if not isinstance(raw, dict):
            return
        loaded: dict[str, dict[str, Any]] = {}
        for chat_key, entry in raw.items():
            if not isinstance(chat_key, str) or not isinstance(entry, dict):
                continue
            loaded[chat_key] = {
                "message_id": str(entry.get("message_id") or ""),
                "pinned": bool(entry.get("pinned", False)),
                "enabled": bool(entry.get("enabled", True)),
                "last_hash": str(entry.get("last_hash") or ""),
                "last_updated_at": float(entry.get("last_updated_at") or 0.0),
                "last_activity_at": float(entry.get("last_activity_at") or 0.0),
                "messages_since_panel": int(entry.get("messages_since_panel") or 0),
            }
        self._status_panels = loaded

    def _save_status_panels(self) -> None:
        path = self._status_panel_state_path()
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            payload = json.dumps(self._status_panels, ensure_ascii=False, indent=2)
            fd, tmp_name = tempfile.mkstemp(prefix=".max_status_panels_", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                if os.name != "nt":
                    os.chmod(tmp_name, 0o600)
                os.replace(tmp_name, path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            logger.debug("MAX: failed to persist status panel state: %s", exc)

    def _panel_lock(self, scoped_chat: str) -> asyncio.Lock:
        lock = self._status_panel_locks.get(scoped_chat)
        if lock is None:
            lock = asyncio.Lock()
            self._status_panel_locks[scoped_chat] = lock
        return lock

    # ── Snapshot collection ──────────────────────────────────────────────

    def _panel_hermes_home(self) -> Path:
        try:
            from hermes_constants import get_hermes_home

            return Path(get_hermes_home())
        except Exception:  # noqa: BLE001 — fallback outside Hermes runtime
            return Path.home() / ".hermes"

    def _read_gateway_config_dict(self) -> dict[str, Any]:
        cfg_path = self._panel_hermes_home() / "config.yaml"
        if not cfg_path.is_file():
            return {}
        try:
            import yaml

            data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001 — best-effort config read
            return {}

    def _note_panel_reasoning_selection(
        self, scoped_chat: str, raw_value: str, *, persist_global: bool = False,
    ) -> None:
        """Track per-chat reasoning overrides for the status panel."""
        if not scoped_chat:
            return
        value = (raw_value or "").strip().lower()
        if value == "reset" or persist_global:
            self._panel_reasoning_overrides.pop(scoped_chat, None)
        elif value in {"none", "off", "false", "disabled"}:
            self._panel_reasoning_overrides[scoped_chat] = "off"
        elif value in {"minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
            self._panel_reasoning_overrides[scoped_chat] = value

    def _clear_panel_reasoning_override(self, scoped_chat: str) -> None:
        if scoped_chat and hasattr(self, "_panel_reasoning_overrides"):
            self._panel_reasoning_overrides.pop(scoped_chat, None)

    def _read_session_entry_dict(self, scoped_chat: str, session_key: str) -> dict[str, Any]:
        # Primary store (Hermes v1.0+): state.db gateway_routing table
        try:
            from hermes_state import SessionDB

            db = SessionDB()
            try:
                raw_entries = db.load_gateway_routing_entries()
            finally:
                db.close()
            if isinstance(raw_entries, dict):
                if session_key and session_key in raw_entries:
                    parsed = json.loads(raw_entries[session_key])
                    if isinstance(parsed, dict):
                        return parsed
                if scoped_chat.startswith("user:"):
                    owner = scoped_chat.split(":", 1)[1]
                    for raw_json in raw_entries.values():
                        try:
                            entry = json.loads(raw_json)
                        except (TypeError, ValueError):
                            continue
                        if not isinstance(entry, dict):
                            continue
                        origin = entry.get("origin")
                        if (
                            isinstance(origin, dict)
                            and str(origin.get("platform") or "").lower() == "max"
                            and str(origin.get("chat_id") or "") == scoped_chat
                            and str(origin.get("user_id") or owner) == owner
                        ):
                            return entry
        except Exception as exc:  # noqa: BLE001 — fall back to sessions.json
            logger.debug("[max:panel] state.db routing lookup failed: %s", exc)

        # Fallback: legacy sessions.json mirror
        sessions_path = self._panel_hermes_home() / "sessions" / "sessions.json"
        if not sessions_path.is_file():
            return {}
        try:
            raw = json.loads(sessions_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        if session_key and isinstance(raw.get(session_key), dict):
            return raw[session_key]
        # Fallback by chat is only safe for the exact owner DM. In groups a
        # chat match can select another member's per-user session, leaking
        # titles, IDs and token counts through the shared panel.
        if scoped_chat.startswith("user:"):
            owner = scoped_chat.split(":", 1)[1]
            for key, entry in raw.items():
                if str(key).startswith("_") or not isinstance(entry, dict):
                    continue
                origin = entry.get("origin")
                if not isinstance(origin, dict):
                    continue
                if (
                    str(origin.get("platform") or "").lower() == "max"
                    and str(origin.get("chat_id") or "") == scoped_chat
                    and str(origin.get("user_id") or owner) == owner
                ):
                    return entry
        return {}

    def _read_session_db_row(self, session_id: str) -> dict[str, Any]:
        if not session_id:
            return {}
        try:
            from hermes_state import SessionDB

            db = SessionDB()
            try:
                row = db.get_session(session_id)
                return dict(row) if isinstance(row, dict) else {}
            finally:
                db.close()
        except Exception:  # noqa: BLE001 — SessionDB may be unavailable in isolated tests
            return {}

    def _resolve_session_key_for_panel(self, scoped_chat: str) -> str:
        chat_type = "dm" if scoped_chat.startswith("user:") else "group"
        user_id = scoped_chat.split(":", 1)[1] if scoped_chat.startswith("user:") else ""
        try:
            source = self.build_source(
                chat_id=scoped_chat,
                chat_name=scoped_chat,
                chat_type=chat_type,
                user_id=user_id,
                user_name=user_id,
            )
            return str(self._source_session_key(source) or "")
        except Exception:  # noqa: BLE001 — fallback when Core helper unavailable
            return ""

    def _collect_status_panel_snapshot(self, scoped_chat: str) -> dict[str, Any]:
        """Collect session, model, reasoning, approval, and context facts for one chat.

        Group panels are shared by every participant, so they never read a
        member's session entry or database row: only profile-level model and
        approval settings are shown, without titles, session IDs or token
        counters. The snapshot carries ``is_group`` so rendering labels the
        card as a chat panel and drops the per-member context line instead of
        showing permanent zeros.
        """
        cfg = self._read_gateway_config_dict()
        is_group = not scoped_chat.startswith("user:")
        if is_group:
            session_key = ""
            entry: dict[str, Any] = {}
            db_row: dict[str, Any] = {}
        else:
            session_key = self._resolve_session_key_for_panel(scoped_chat)
            entry = self._read_session_entry_dict(scoped_chat, session_key)
            session_id = str(entry.get("session_id") or "")
            db_row = self._read_session_db_row(session_id) if session_id else {}

        session_id = "" if is_group else str(entry.get("session_id") or "")

        title = "" if is_group else str(db_row.get("title") or entry.get("display_name") or "").strip()
        is_running = False if is_group else bool(entry.get("active_turn_token"))

        model_cfg = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
        override = (
            entry.get("model_override")
            if not is_group and isinstance(entry.get("model_override"), dict)
            else {}
        )
        model_name = str(
            override.get("model")
            or ("" if is_group else db_row.get("model"))
            or model_cfg.get("default")
            or model_cfg.get("model")
            or ""
        ).strip()
        provider_name = str(
            override.get("provider")
            or model_cfg.get("provider")
            or ""
        ).strip()

        agent_cfg = cfg.get("agent") if isinstance(cfg.get("agent"), dict) else {}
        display_cfg = cfg.get("display") if isinstance(cfg.get("display"), dict) else {}
        override_effort = getattr(self, "_panel_reasoning_overrides", {}).get(scoped_chat)
        if override_effort:
            reasoning_effort = override_effort
        else:
            raw_effort = agent_cfg.get("reasoning_effort")
            if raw_effort is False:
                reasoning_effort = "off"
            elif raw_effort in (None, ""):
                reasoning_effort = "default"
            else:
                reasoning_effort = str(raw_effort).strip().lower()
        platforms_display = display_cfg.get("platforms") if isinstance(display_cfg.get("platforms"), dict) else {}
        max_display = platforms_display.get("max") if isinstance(platforms_display.get("max"), dict) else {}
        if isinstance(max_display.get("show_reasoning"), bool):
            show_reasoning = bool(max_display["show_reasoning"])
        else:
            show_reasoning = bool(display_cfg.get("show_reasoning", False))

        approvals_cfg = cfg.get("approvals") if isinstance(cfg.get("approvals"), dict) else {}
        approval_mode = str(approvals_cfg.get("mode") or "manual").strip().lower()
        if approval_mode not in {"manual", "smart", "off"}:
            approval_mode = "manual"
        yolo = False if is_group else bool(entry.get("yolo", False))

        context_used = 0 if is_group else int(entry.get("last_prompt_tokens") or 0)
        total_tokens = 0 if is_group else int(entry.get("total_tokens") or db_row.get("total_tokens") or 0)
        message_count = 0 if is_group else int(db_row.get("message_count") or 0)

        config_ctx_len: int | None = None
        raw_ctx = model_cfg.get("context_length")
        if isinstance(raw_ctx, int) and not isinstance(raw_ctx, bool) and raw_ctx > 0:
            config_ctx_len = raw_ctx

        context_total = config_ctx_len or 0
        if not context_total and model_name:
            try:
                from agent.model_metadata import get_model_context_length

                resolved_len = get_model_context_length(
                    model_name,
                    config_context_length=config_ctx_len,
                    provider=provider_name,
                )
                if isinstance(resolved_len, int) and resolved_len > 0:
                    context_total = resolved_len
            except Exception as exc:  # noqa: BLE001 — optional Core helper
                logger.debug("[max:panel] pending approval lookup failed: %s", exc)

        return {
            "is_group": is_group,
            "session_id": session_id,
            "title": title,
            "status": "running" if is_running else "idle",
            "model": model_name or "default",
            "provider": provider_name,
            "reasoning_effort": reasoning_effort,
            "show_reasoning": show_reasoning,
            "approval_mode": approval_mode,
            "yolo": yolo,
            "context_used": context_used,
            "context_total": context_total,
            "message_count": message_count,
            "total_tokens": total_tokens,
        }

    # ── Rendering ────────────────────────────────────────────────────────

    def _render_status_panel(
        self,
        snapshot: dict[str, Any],
        *,
        now_str: str | None = None,
    ) -> tuple[str, list[list[dict[str, str]]], str]:
        """Render the status panel markdown, inline keyboard, and dedup hash."""
        sid = str(snapshot.get("session_id") or "")
        sid_short = sid[:8] if sid else "new"
        title = _clean_panel_text(snapshot.get("title") or "", 44)
        is_group = bool(snapshot.get("is_group"))
        if is_group:
            # Group cards carry no per-member session facts; never show `new`.
            header = "📌 **Чат** · группа"
        else:
            header = f"📌 **Сессия** · `{sid_short}`" + (f" — _{title}_" if title else "")

        status = str(snapshot.get("status") or "idle")
        status_line = "⚙️ Статус: `running`" if status == "running" else "🟢 Статус: `idle`"

        model = _clean_panel_text(snapshot.get("model") or "default", 48)
        provider = _clean_panel_text(snapshot.get("provider") or "", 24)
        model_line = f"🤖 Модель: `{model}`" + (f" (`{provider}`)" if provider else "")

        effort = _clean_panel_text(snapshot.get("reasoning_effort") or "default", 16)
        show_r = "on" if snapshot.get("show_reasoning") else "off"
        reasoning_line = f"💭 Размышление: `{effort}` (показ: `{show_r}`)"

        appr = _clean_panel_text(snapshot.get("approval_mode") or "manual", 16)
        yolo = "on" if snapshot.get("yolo") else "off"
        approval_line = f"🛡 Апрув: `{appr}` · YOLO: `{yolo}`"

        ctx_used = int(snapshot.get("context_used") or 0)
        ctx_total = int(snapshot.get("context_total") or 0)
        msg_count = int(snapshot.get("message_count") or 0)
        if is_group:
            # No per-member context counters exist for a shared group card.
            ctx_line = ""
        elif ctx_total > 0:
            bar, pct = _context_bar(ctx_used, ctx_total)
            ctx_line = (
                f"📊 Контекст: `{bar} {pct}%` "
                f"(`{_fmt_tokens(ctx_used)} / {_fmt_tokens(ctx_total)}` · {msg_count} сообщ.)"
            )
        elif ctx_used > 0:
            ctx_line = f"📊 Контекст: `{_fmt_tokens(ctx_used)}` токенов · {msg_count} сообщ."
        else:
            ctx_line = f"📊 Контекст: `0` · {msg_count} сообщ."

        semantic_lines = [
            header,
            status_line,
            model_line,
            reasoning_line,
            approval_line,
        ]
        if ctx_line:
            semantic_lines.append(ctx_line)
        buttons: list[list[dict[str, str]]] = [
            [
                {"type": "callback", "text": "🔄 Обновить", "payload": "panel:refresh"},
                {"type": "callback", "text": "🤖 Модель", "payload": "panel:model"},
                {"type": "callback", "text": "💭 Размышление", "payload": "panel:reasoning"},
            ],
            [
                {"type": "callback", "text": "🛡 Апрув", "payload": "panel:approval"},
                {"type": "callback", "text": "📋 Сессия", "payload": "panel:sessions"},
            ],
        ]

        hash_input = "\n".join(semantic_lines) + json.dumps(buttons, sort_keys=True, ensure_ascii=False)
        content_hash = hashlib.sha256(hash_input.encode("utf-8")).hexdigest()[:16]

        stamp = now_str or datetime.now(tz=UTC).astimezone().strftime("%H:%M")
        text = "\n".join([*semantic_lines, f"🕒 Обновлено: `{stamp}`"])[:MAX_MESSAGE_LENGTH]
        return text, buttons, content_hash

    # ── Pinning & Delivery ───────────────────────────────────────────────

    async def _pin_chat_message(self, scoped_chat: str, message_id: str) -> bool:
        """Pin a message in a group chat via MAX API PUT /chats/{chatId}/pin.

        MAX Bot API only supports pinning in group chats/channels where the bot
        is an administrator. DM chats (`user:*`) skip pinning gracefully.
        """
        if not self._http_client or not message_id:
            return False
        if not scoped_chat.startswith("chat:"):
            return False
        target_id = self._resolve_chat_id(scoped_chat)
        if not target_id:
            return False
        client = self._http_client
        try:
            client = await self._ensure_http_client()
            resp = await client.put(
                f"{MAX_API_BASE}/chats/{target_id}/pin",
                json={"message_id": message_id, "notify": False},
                timeout=httpx.Timeout(10.0),
            )
            if resp.status_code == 200:
                data = resp.json() if hasattr(resp, "json") else {}
                check_max_json_response(data)
                return True
            if scoped_chat not in self._status_panel_pin_warned:
                self._status_panel_pin_warned.add(scoped_chat)
                logger.warning(
                    "MAX: status panel pin returned HTTP %s for %s (continuing without pin)",
                    resp.status_code,
                    scoped_chat,
                )
            return False
        except Exception as exc:  # noqa: BLE001 — pin is best-effort
            self._note_transport_failure(exc, client)
            if scoped_chat not in self._status_panel_pin_warned:
                self._status_panel_pin_warned.add(scoped_chat)
                logger.debug("MAX: status panel pin failed for %s: %s", scoped_chat, exc)
            return False

    def _status_panel_allowed_for_chat(self, scoped_chat: str, *, explicit: bool = False) -> bool:
        entry = self._status_panels.get(scoped_chat)
        if entry is not None and entry.get("enabled") is False and not explicit:
            return False
        is_dm = scoped_chat.startswith("user:")
        if is_dm and getattr(self, "_status_panel_dm_mode", "anchor") == "off" and not explicit:
            return False
        if explicit:
            return True
        if not is_dm:
            # Group cards are shared by every participant and show no session
            # data, so they are never auto-created: only `/panel on` (explicit)
            # posts one. An already-enabled entry keeps refreshing.
            return entry is not None and entry.get("enabled") is True
        if entry is not None and entry.get("enabled") is True:
            return True
        return bool(getattr(self, "_status_panel_enabled", True) and getattr(self, "_status_panel_auto_create", True))

    async def ensure_status_panel(
        self,
        scoped_chat: str,
        *,
        force: bool = False,
        repin: bool = False,
        explicit: bool = False,
    ) -> bool:
        """Create, edit in place, or repost+pin the status panel for ``scoped_chat``."""
        if not scoped_chat or not self._http_client:
            return False
        if not self._status_panel_allowed_for_chat(scoped_chat, explicit=explicit):
            return False

        async with self._panel_lock(scoped_chat):
            snapshot = await asyncio.to_thread(self._collect_status_panel_snapshot, scoped_chat)
            text, buttons, content_hash = self._render_status_panel(snapshot)
            now = time.time()

            entry = self._status_panels.get(scoped_chat)
            if entry is None:
                entry = {
                    "message_id": "",
                    "pinned": False,
                    "enabled": True,
                    "last_hash": "",
                    "last_updated_at": 0.0,
                    "last_activity_at": now,
                    "messages_since_panel": 0,
                }
                self._status_panels[scoped_chat] = entry
            elif explicit:
                entry["enabled"] = True

            is_dm = scoped_chat.startswith("user:")
            dm_mode = getattr(self, "_status_panel_dm_mode", "anchor")
            should_repost = bool(
                repin
                or (
                    is_dm
                    and dm_mode == "repost"
                    and entry.get("message_id")
                    and int(entry.get("messages_since_panel") or 0) >= STATUS_PANEL_REPOST_THRESHOLD
                )
            )

            existing_mid = str(entry.get("message_id") or "")
            if existing_mid and not should_repost:
                if not force and entry.get("last_hash") == content_hash:
                    return True
                edit_res = await self._edit_interactive(scoped_chat, existing_mid, text, buttons)
                if edit_res.success:
                    entry["last_hash"] = content_hash
                    entry["last_updated_at"] = now
                    self._save_status_panels()
                    return True
                # Edit failed (e.g. deleted or too old) — fall through to recreate.
                logger.debug("MAX: status panel edit failed for %s (%s); recreating", scoped_chat, existing_mid)

            post_res = await self._post_interactive(scoped_chat, text, buttons)
            if not post_res.success or not post_res.message_id:
                return False

            new_mid = str(post_res.message_id)
            pinned = await self._pin_chat_message(scoped_chat, new_mid)
            entry["message_id"] = new_mid
            entry["pinned"] = pinned
            entry["enabled"] = True
            entry["last_hash"] = content_hash
            entry["last_updated_at"] = now
            entry["messages_since_panel"] = 0
            self._save_status_panels()
            if existing_mid and should_repost and existing_mid != new_mid:
                try:
                    await self.delete_message(scoped_chat, existing_mid)
                except Exception as exc:  # noqa: BLE001 — best-effort cleanup
                    logger.debug("[max:panel] failed to delete old panel %s: %s", existing_mid, exc)
            return True

    # ── Background refresh & scheduling ──────────────────────────────────

    def _start_status_panel_loop(self) -> None:
        interval = int(getattr(self, "_status_panel_interval", STATUS_PANEL_DEFAULT_INTERVAL))
        if not getattr(self, "_status_panel_enabled", True) or interval <= 0:
            return
        if self._status_panel_loop_task and not self._status_panel_loop_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._status_panel_loop_task = loop.create_task(self._status_panel_periodic_loop(interval))

    def _stop_status_panel_loop(self) -> None:
        task = getattr(self, "_status_panel_loop_task", None)
        if task and not task.done():
            task.cancel()
        self._status_panel_loop_task = None
        for pending in list(getattr(self, "_status_panel_refresh_tasks", {}).values()):
            if pending and not pending.done():
                pending.cancel()
        if hasattr(self, "_status_panel_refresh_tasks"):
            self._status_panel_refresh_tasks.clear()

    async def _status_panel_periodic_loop(self, interval: int) -> None:
        try:
            while getattr(self, "_running", False):
                await asyncio.sleep(interval)
                if not getattr(self, "_running", False):
                    break
                now = time.time()
                for scoped_chat, entry in list(self._status_panels.items()):
                    if not entry.get("enabled", True):
                        continue
                    last_act = float(entry.get("last_activity_at") or 0.0)
                    if now - last_act > STATUS_PANEL_ACTIVE_WINDOW:
                        continue
                    try:
                        await self.ensure_status_panel(scoped_chat, force=False)
                    except Exception as exc:  # noqa: BLE001 — background loop must never crash
                        logger.debug("MAX: periodic status panel refresh failed for %s: %s", scoped_chat, exc)
        except asyncio.CancelledError:
            return

    def _schedule_status_panel_refresh(
        self,
        scoped_chat: str,
        *,
        count_outbound: bool = False,
        delay: float = STATUS_PANEL_DEBOUNCE_SECONDS,
        force: bool = False,
    ) -> None:
        """Record chat activity and schedule a debounced status panel refresh."""
        if not scoped_chat:
            return
        if not self._status_panel_allowed_for_chat(scoped_chat):
            return
        now = time.time()
        entry = self._status_panels.get(scoped_chat)
        if entry is not None:
            entry["last_activity_at"] = now
            if count_outbound:
                entry["messages_since_panel"] = int(entry.get("messages_since_panel") or 0) + 1
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        existing = self._status_panel_refresh_tasks.get(scoped_chat)
        if existing and not existing.done():
            existing.cancel()

        async def _runner() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.ensure_status_panel(scoped_chat, force=force)
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001 — refresh must not disrupt messaging
                logger.debug("MAX: debounced status panel refresh failed for %s: %s", scoped_chat, exc)
            finally:
                if self._status_panel_refresh_tasks.get(scoped_chat) is task:
                    self._status_panel_refresh_tasks.pop(scoped_chat, None)

        task = loop.create_task(_runner())
        self._status_panel_refresh_tasks[scoped_chat] = task

    # ── Synthetic slash-command dispatch ─────────────────────────────────

    def _panel_command_event(self, scoped_chat: str, user_id: str, command_text: str):
        from gateway.platforms.base import MessageEvent, MessageType

        chat_type = "dm" if scoped_chat.startswith("user:") else "group"
        source = self.build_source(
            chat_id=scoped_chat,
            chat_name=scoped_chat,
            chat_type=chat_type,
            user_id=str(user_id),
            user_name=str(user_id),
        )
        return MessageEvent(
            text=command_text,
            message_type=MessageType.TEXT,
            source=source,
            message_id=f"panel_cmd_{uuid.uuid4().hex[:10]}",
        )

    # ── Approval/YOLO separate temporary picker ──────────────────────────

    async def _post_panel_approval_picker(self, scoped_chat: str, user_id: str) -> None:
        snapshot = await asyncio.to_thread(self._collect_status_panel_snapshot, scoped_chat)
        cur_mode = str(snapshot.get("approval_mode") or "manual")
        cur_yolo = bool(snapshot.get("yolo", False))
        interaction_id = uuid.uuid4().hex[:12]

        def _tag(mode: str) -> str:
            return " ✅" if cur_mode == mode else ""

        yolo_label = "⚡ YOLO: ON ✅ (выкл)" if cur_yolo else "⚡ YOLO: OFF (вкл)"
        text = (
            "🛡 **Режим апрува команд**\n\n"
            f"Профиль (`approvals.mode`, только админ): `{cur_mode}`\n"
            f"Текущая сессия (`/yolo`): `{'on' if cur_yolo else 'off'}`\n\n"
            "Выберите режим:"
        )
        buttons = [
            [
                {"type": "callback", "text": f"🔒 manual{_tag('manual')}", "payload": f"panel_appr:{interaction_id}:mode:manual"},
                {"type": "callback", "text": f"🧠 smart{_tag('smart')}", "payload": f"panel_appr:{interaction_id}:mode:smart"},
                {"type": "callback", "text": f"🔓 off{_tag('off')}", "payload": f"panel_appr:{interaction_id}:mode:off"},
            ],
            [
                {"type": "callback", "text": yolo_label, "payload": f"panel_appr:{interaction_id}:yolo"},
                {"type": "callback", "text": "❌ Отмена", "payload": f"panel_appr:{interaction_id}:cancel"},
            ],
        ]
        res = await self._post_interactive(scoped_chat, text, buttons)
        if res.success and res.message_id:
            now = time.monotonic()
            self._prune_expired_approval_pickers(now)
            self._panel_approval_pickers[interaction_id] = {
                "owner_user_id": str(user_id),
                "chat_id": scoped_chat,
                "message_id": str(res.message_id),
                "expires_at": now + APPROVAL_PICKER_TTL_SECONDS,
            }

    def _prune_expired_approval_pickers(self, now: float | None = None) -> None:
        """Remove expired approval pickers and cap total in-flight entries at 256."""
        cur = time.monotonic() if now is None else now
        expired = [k for k, v in self._panel_approval_pickers.items() if cur >= float(v.get("expires_at") or 0)]
        for k in expired:
            self._panel_approval_pickers.pop(k, None)
        while len(self._panel_approval_pickers) >= 256:
            oldest = next(iter(self._panel_approval_pickers), None)
            if oldest is None:
                break
            self._panel_approval_pickers.pop(oldest, None)

    def _panel_admin_allowed(self, scoped_chat: str, user_id: str) -> bool:
        """Restrict group admin actions to an explicit group admin list.

        Empty configuration denies (fail closed); the cross-session owner list
        is unrelated to group administration and must never be used here.
        """
        if not scoped_chat.startswith("chat:"):
            return True
        allowed = getattr(self, "_group_admin_users", None) or set()
        return bool(str(user_id)) and str(user_id) in {str(v) for v in allowed}

    async def _handle_panel_approval_callback(
        self,
        data: str,
        user_id: str,
        scoped_chat: str,
        message_id: str,
    ):
        """Handle callback from the separate temporary approval/YOLO picker."""
        parts = data.split(":", 3)
        if len(parts) < 3:
            return None
        interaction_id = parts[1]
        action = parts[2]
        arg = parts[3] if len(parts) >= 4 else ""

        record = self._panel_approval_pickers.get(interaction_id)
        if not record:
            return None
        if time.monotonic() >= float(record.get("expires_at") or 0):
            self._panel_approval_pickers.pop(interaction_id, None)
            return None
        if (
            str(record.get("owner_user_id") or "") != str(user_id)
            or str(record.get("chat_id") or "") != str(scoped_chat)
            or not message_id
            or str(record.get("message_id") or "") != str(message_id)
        ):
            return None

        if not self._panel_admin_allowed(scoped_chat, user_id):
            return None

        self._panel_approval_pickers.pop(interaction_id, None)
        await self._remove_picker_message(scoped_chat, message_id, "🛡 Выбор апрува завершён")

        if action == "cancel":
            return None
        if action == "mode" and arg in {"manual", "smart", "off"}:
            self._schedule_status_panel_refresh(scoped_chat, delay=1.0, force=True)
            return self._panel_command_event(scoped_chat, user_id, f"/approvals {arg}")
        if action == "yolo":
            self._schedule_status_panel_refresh(scoped_chat, delay=1.0, force=True)
            return self._panel_command_event(scoped_chat, user_id, "/yolo")
        return None

    # ── Generic Choice Picker (for Core /reasoning, /fast, etc.) ─────────

    async def send_choice_picker(
        self,
        chat_id: str,
        title: str,
        choices: list[dict[str, Any]],
        session_key: str,
        on_choice_selected,
        metadata: dict[str, Any] | None = None,
    ):
        """Send an interactive choice picker with callback buttons (Core contract)."""
        from gateway.platforms.base import SendResult

        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        scope = str(chat_id)
        owner = self._model_picker_owner(scope, metadata, session_key)
        if not owner:
            return SendResult(success=False, error="Choice picker requester is unknown")

        interaction_id = uuid.uuid4().hex[:12]
        choice_values: list[str] = []
        buttons: list[list[dict[str, str]]] = []
        row: list[dict[str, str]] = []
        for idx, item in enumerate(choices[:30]):
            val = str(item.get("value") or "")
            label = str(item.get("label") or val)[:36]
            tag = " ✅" if item.get("is_current") else ""
            choice_values.append(val)
            row.append({
                "type": "callback",
                "text": f"{label}{tag}"[:40],
                "payload": f"choice:{interaction_id}:{idx}",
            })
            if len(row) >= 2:
                buttons.append(row)
                row = []
        if row:
            buttons.append(row)
        buttons.append([{
            "type": "callback",
            "text": "❌ Отмена",
            "payload": f"choice:{interaction_id}:cancel",
        }])

        reply_to = (metadata or {}).get("reply_to_message_id") if metadata else None
        res = await self._post_interactive(scope, str(title)[:MAX_MESSAGE_LENGTH], buttons, reply_to=reply_to)
        if res.success and res.message_id:
            self._choice_pickers[interaction_id] = {
                "owner_user_id": str(owner),
                "chat_id": scope,
                "message_id": str(res.message_id),
                "choices": choice_values,
                "on_choice_selected": on_choice_selected,
                "expires_at": time.monotonic() + CHOICE_PICKER_TTL_SECONDS,
            }
        return res

    async def _handle_choice_callback(
        self,
        data: str,
        user_id: str,
        scoped_chat: str,
        message_id: str,
    ):
        """Handle `choice:<interaction_id>:<idx|cancel>` callback."""
        parts = data.split(":", 2)
        if len(parts) < 3:
            return
        interaction_id = parts[1]
        token = parts[2]

        record = self._choice_pickers.get(interaction_id)
        if not record:
            return
        if time.monotonic() >= float(record.get("expires_at") or 0):
            self._choice_pickers.pop(interaction_id, None)
            return
        if (
            str(record.get("owner_user_id") or "") != str(user_id)
            or str(record.get("chat_id") or "") != str(scoped_chat)
            or not message_id
            or str(record.get("message_id") or "") != str(message_id)
        ):
            return

        self._choice_pickers.pop(interaction_id, None)
        await self._remove_picker_message(scoped_chat, message_id, "✅ Выбор завершён")
        if token == "cancel":
            return

        try:
            idx = int(token)
        except ValueError:
            return
        choices = record.get("choices") or []
        if not 0 <= idx < len(choices):
            return

        value = str(choices[idx])
        cb = record.get("on_choice_selected")
        if cb is not None:
            try:
                result_text = await cb(scoped_chat, value)
            except Exception as exc:  # noqa: BLE001 — adapter must not crash on Core callback
                result_text = f"❌ Ошибка: {exc}"
            if result_text:
                await self.send(scoped_chat, str(result_text))

        if value.lower() in _REASONING_EFFORT_VALUES or value.lower() == "reset":
            self._note_panel_reasoning_selection(scoped_chat, value)
        self._schedule_status_panel_refresh(scoped_chat, delay=0.5, force=True)
        return

    # ── Panel button callbacks ───────────────────────────────────────────

    async def _handle_panel_callback(
        self,
        data: str,
        user_id: str,
        scoped_chat: str,
        message_id: str,
    ):
        """Handle `panel:<action>` callback from the chat's status panel."""
        entry = self._status_panels.get(scoped_chat)
        if not entry or not message_id or str(entry.get("message_id") or "") != str(message_id):
            logger.warning(
                "MAX: rejected status panel callback for chat=%s (message_id mismatch or unknown panel)",
                scoped_chat,
            )
            return None

        parts = data.split(":", 2)
        action = parts[1] if len(parts) >= 2 else ""
        entry["last_activity_at"] = time.time()

        if action == "refresh":
            now = time.monotonic()
            last_click = self._status_panel_refresh_cooldowns.get(scoped_chat, 0.0)
            if now - last_click < STATUS_PANEL_REFRESH_COOLDOWN:
                return None
            self._status_panel_refresh_cooldowns[scoped_chat] = now
            await self.ensure_status_panel(scoped_chat, force=True, explicit=True)
            return None

        if action in {"model", "reasoning"}:
            ev = self._panel_command_event(scoped_chat, user_id, f"/{action}")
            try:
                sk = self._source_session_key(ev.source)
            except Exception:  # noqa: BLE001 — best-effort owner binding
                sk = ""
            if sk and hasattr(self, "_remember_interaction_owner"):
                self._remember_interaction_owner(
                    session_key=sk, chat_id=scoped_chat, user_id=user_id,
                )
            return ev

        if action == "approval":
            if not self._panel_admin_allowed(scoped_chat, user_id):
                await self.send(scoped_chat, "⛔ Управление апрувами в групповом чате доступно только администратору.", voice_after_text=False)
                return None
            await self._post_panel_approval_picker(scoped_chat, user_id)
            return None

        if action == "sessions":
            if getattr(self, "_cross_session", False) and self._cross_session_allowed(user_id):
                await self._handle_cross_sessions("/sessions", scoped_chat, user_id)
                return None
            return self._panel_command_event(scoped_chat, user_id, "/sessions")

        logger.warning("MAX: unhandled status panel action: %s", action)
        return None

    # ── /panel slash command ─────────────────────────────────────────────

    async def _handle_panel_command(self, text: str, scoped_chat: str, user_id: str = "") -> None:
        """Handle `/panel [on|off|refresh|repin]` locally for the current chat."""
        args = text.split()
        sub = args[1].strip().lower() if len(args) >= 2 else "refresh"

        if sub in {"off", "repin"} and not self._panel_admin_allowed(scoped_chat, user_id):
            await self.send(scoped_chat, "⛔ Эта команда панели в групповом чате доступна только администратору.", voice_after_text=False)
            return

        if sub == "off":
            entry = self._status_panels.get(scoped_chat)
            if entry:
                old_mid = str(entry.get("message_id") or "")
                entry["enabled"] = False
                entry["message_id"] = ""
                entry["pinned"] = False
                self._save_status_panels()
                if old_mid:
                    try:
                        await self.delete_message(scoped_chat, old_mid)
                    except Exception as exc:  # noqa: BLE001 — best-effort cleanup
                        logger.debug("[max:panel] failed to delete panel %s: %s", old_mid, exc)
            else:
                self._status_panels[scoped_chat] = {
                    "message_id": "",
                    "pinned": False,
                    "enabled": False,
                    "last_hash": "",
                    "last_updated_at": 0.0,
                    "last_activity_at": time.time(),
                    "messages_since_panel": 0,
                }
                self._save_status_panels()
            await self.send(scoped_chat, "📌 Панель статуса отключена для этого чата.", voice_after_text=False)
            return

        if sub == "repin":
            ok = await self.ensure_status_panel(scoped_chat, force=True, repin=True, explicit=True)
            if not ok:
                await self.send(scoped_chat, "⚠️ Не удалось пересоздать панель статуса.", voice_after_text=False)
                return
            pinned = bool((self._status_panels.get(scoped_chat) or {}).get("pinned"))
            await self.send(
                scoped_chat,
                "📌 Панель статуса закреплена заново." if pinned
                else "📌 Панель статуса пересоздана (закрепить не удалось).",
                voice_after_text=False,
            )
            return

        if sub in {"on", "refresh"}:
            ok = await self.ensure_status_panel(scoped_chat, force=True, explicit=True)
            if not ok:
                await self.send(scoped_chat, "⚠️ Не удалось обновить панель статуса.", voice_after_text=False)
                return
            entry = self._status_panels.get(scoped_chat) or {}
            if scoped_chat.startswith("chat:"):
                reply = (
                    "🔄 Панель статуса обновлена (сообщение закреплено в чате)."
                    if entry.get("pinned")
                    else "🔄 Панель статуса обновлена (сообщение в чате, без закрепления)."
                )
            else:
                reply = "🔄 Панель статуса обновлена."
            # Editing a MAX message emits no notification, so an explicit
            # `/panel` needs a visible reply or it looks like a no-op.
            await self.send(scoped_chat, reply, voice_after_text=False)
            return

        await self.send(
            scoped_chat,
            "Использование: `/panel [on|off|refresh|repin]`",
            voice_after_text=False,
        )
