from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime

from .base import MaxBaseMixin

logger = logging.getLogger(__name__)
MAX_MESSAGE_LENGTH = 4000
PICKER_TTL_SECONDS = 900.0
QUOTE_LIMIT = 96
CONTEXT_QUOTE_LIMIT = 280
RESUME_TAIL_CHUNK_LIMIT = 3600  # conservative headroom below MAX's 4000-char limit
SOURCE_EMOJI = {
    "cli": "💻", "telegram": "📱", "max": "🟣", "discord": "🎮",
    "webui": "🌐", "desktop": "🖥️", "api_server": "🔌", "cron": "⏰",
    "slack": "💬", "matrix": "🧩",
}


def _clean_text(value: object, limit: int) -> str:
    """Collapse whitespace and drop markdown controls in user-controlled text."""
    text = " ".join(str(value or "").split())
    text = re.sub(r"[_*`\\\[\]]", "", text)
    return text[:limit]


def _format_timestamp(value: object) -> str:
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(value, tz=UTC).astimezone()
        else:
            raw = str(value)
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            dt = dt.astimezone()
        return dt.strftime("%Y/%m/%d %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "время неизвестно"


class SessionsMixin(MaxBaseMixin):
    """Owner-only cross-platform session picker with context restoration."""

    def _session_picker_card(
        self, rows: list[dict], search: str | None = None, interaction_id: str = "",
        *, include_all: bool = True, limit: int | None = None,
    ) -> tuple[str, list[list[dict[str, str]]]]:
        rows = rows[:self._sessions_limit if limit is None else limit]
        header = (f"🔍 **Сессии по запросу «{_clean_text(search, 80)}»**" if search
                  else ("📋 **Выбор сессии** (все платформы / all platforms):" if include_all
                        else "📋 **Выбор сессии** (только MAX):"))
        lines = [header, ""]
        keyboard: list[list[dict[str, str]]] = []
        buttons: list[dict[str, str]] = []
        item_budget = (MAX_MESSAGE_LENGTH - 550) // max(1, len(rows))
        title_limit = min(60, max(16, item_budget // 4))
        quote_limit = min(QUOTE_LIMIT, max(0, item_budget - 160))
        for index, session in enumerate(rows, 1):
            source = str(session.get("source") or "?")
            emoji = SOURCE_EMOJI.get(source, "📄")
            title = _clean_text(session.get("title") or "(без названия)", title_limit)
            raw_quote = " ".join(str(session.get("preview") or "").split())
            quote = _clean_text(raw_quote, quote_limit)
            stamp = _format_timestamp(session.get("last_active") or session.get("started_at"))
            sid = str(session.get("id") or "")[:12]
            try:
                count = int(session.get("message_count") or 0)
            except (ValueError, TypeError):
                count = 0
            lines.append(f"**{index}.** {emoji} **{_clean_text(source, 20)}** — {title}")
            if quote:
                suffix = "…" if len(raw_quote) > quote_limit else ""
                lines.append(f"   _«{quote}{suffix}»_")
            lines.append(f"   🕒 `{stamp}` • 💬 {count} сообщ.")
            if sid:
                lines.append(f"   `{sid}...`")
            lines.append("")
            buttons.append({
                "type": "callback", "text": f"{emoji} {index}",
                "payload": f"session:{interaction_id}:pick:{index}",
            })
            if len(buttons) == 5:
                keyboard.append(buttons)
                buttons = []
        if buttons:
            keyboard.append(buttons)
        action_row: list[dict[str, str]] = [
            {"type": "callback", "text": "🔄 Обновить",
             "payload": f"session:{interaction_id}:refresh"},
        ]
        if not search:
            action_row.append({
                "type": "callback",
                "text": "🟣 MAX" if include_all else "🌐 Все",
                "payload": f"session:{interaction_id}:scope",
            })
        action_row.append(
            {"type": "callback", "text": "❌ Отмена",
             "payload": f"session:{interaction_id}:cancel"},
        )
        keyboard.append(action_row)
        lines.append("Нажмите кнопку с номером нужной сессии.")
        lines.append("`/resume <id>` — переключиться • `/sessions all` — все платформы")
        lines.append("`/sessions search <query>` — поиск по сессиям")
        text = "\n".join(lines)
        return text, keyboard

    @staticmethod
    def _query_sessions(search: str | None, include_all: bool = False, limit: int = 10) -> list[dict]:
        from hermes_state import SessionDB

        kwargs: dict = {
            "limit": limit,
            "include_archived": False,
            "order_by_last_active": True,
        }
        if search:
            kwargs["search_query"] = search
        if not include_all and not search:
            kwargs["source"] = "max"
        db = SessionDB()
        try:
            return db.list_sessions_rich(**kwargs)[:limit]
        finally:
            db.close()

    @staticmethod
    def _session_context_with_tail(session_id: str) -> tuple[str, str, str, list[tuple[str, str]]]:
        """Return (first user message, latest user/assistant message, role, last 2 messages)."""
        from hermes_state import SessionDB

        first = last = role = ""
        tail: list[tuple[str, str]] = []
        db = None
        try:
            db = SessionDB()
            messages = db.get_messages(session_id, include_ancestors=True)
        except Exception:  # noqa: BLE001 — context reminder is best-effort
            return first, last, role, tail
        finally:
            if db is not None:
                try:
                    db.close()
                except Exception:  # noqa: BLE001, S110 — close must not hide the context path
                    pass
        for message in messages:
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            msg_role = str(message.get("role") or "")
            if msg_role == "user" and not first:
                first = content
            if msg_role in {"user", "assistant"}:
                last, role = content, msg_role
                tail.append((msg_role, content))
        return first, last, role, tail[-2:]

    @staticmethod
    def _session_context(session_id: str) -> tuple[str, str, str]:
        """Return (first user message, latest user/assistant message and role)."""
        first, last, role, _tail = SessionsMixin._session_context_with_tail(session_id)
        return first, last, role

    def _format_tail_chunks(self, role: str, content: str) -> list[str]:
        """Format one replayed history message into chunks <= RESUME_TAIL_CHUNK_LIMIT."""
        label = "🤖 **Агент:**\n" if role == "assistant" else "👤 **Вы:**\n"
        text = content.strip()
        if not text:
            return []
        if len(label) + len(text) <= RESUME_TAIL_CHUNK_LIMIT:
            return [label + text]

        splitter = getattr(self, "_split_outbound_text", None)

        def _split(value: str, budget: int) -> list[str]:
            if callable(splitter):
                return splitter(value, limit=budget)
            return [value[i : i + budget] for i in range(0, len(value), budget)]

        # Reserve headroom for role label + "(i/n)\n" prefix on every chunk.
        base_budget = max(1, RESUME_TAIL_CHUNK_LIMIT - len(label))
        chunks = _split(text, base_budget)
        for _ in range(8):
            if len(chunks) <= 1:
                break
            prefix_len = len(f"({len(chunks)}/{len(chunks)})\n")
            budget = max(1, RESUME_TAIL_CHUNK_LIMIT - len(label) - prefix_len)
            renumbered = _split(text, budget)
            if len(renumbered) == len(chunks):
                chunks = renumbered
                break
            chunks = renumbered

        total = len(chunks)
        if total == 1:
            return [label + chunks[0]]
        return [
            f"{label}({idx}/{total})\n{part}" if idx == 1 else f"({idx}/{total})\n{part}"
            for idx, part in enumerate(chunks, start=1)
        ]

    async def _send_session_tail(self, scoped_chat: str, tail: list[tuple[str, str]]) -> None:
        """Send up to 2 recent user/assistant messages in full without triggering auto-TTS."""
        if not getattr(self, "_sessions_resume_full_tail", True) or not tail:
            return
        for msg_role, msg_content in tail:
            for chunk in self._format_tail_chunks(msg_role, msg_content):
                await self.send(scoped_chat, chunk, voice_after_text=False)

    async def _handle_cross_sessions(self, text: str, chat_id: str, user_id: str = "") -> None:
        """Handle /sessions and /resume (no-arg) with an owner‑only picker.
        Supports:
        - `/sessions` → only MAX platform sessions.
        - `/sessions all` → all platforms.
        - `/sessions search <query>` → search across all platforms.
        """
        if not self._cross_session_allowed(user_id):
            logger.warning("MAX: cross-session request denied: user=%r chat=%r", user_id, chat_id)
            return
        parts = text.split(maxsplit=1)
        args = parts[1].strip() if len(parts) > 1 else ""
        mode_parts = args.split(maxsplit=1)
        mode = mode_parts[0] if mode_parts else ""
        query = mode_parts[1] if len(mode_parts) > 1 else ""
        mode = mode.lower()
        search = query.strip() if mode == "search" else None
        if not parts or parts[0] != "/sessions" or mode not in {"", "max", "all", "search"} or (mode == "search" and not search) or (mode in {"all", "max"} and query):
            await self.send(chat_id, "Usage: `/sessions [max|all]` or `/sessions search <query>`; `/resume <id>`")
            return
        include_all = mode in {"all", "search"} or (not mode and self._sessions_default_all)
        limit = self._sessions_limit
        try:
            rows = await asyncio.to_thread(self._query_sessions, search, include_all=include_all, limit=limit)
        except ImportError:
            await self.send(chat_id, "⚠️ Session store not available")
            return
        except Exception as exc:  # noqa: BLE001 — adapter must not crash on store errors
            logger.warning("MAX: SessionDB query failed: %s", exc)
            await self.send(chat_id, "⚠️ Не удалось получить список сессий.")
            return
        if not rows:
            await self.send(chat_id, "📭 **Сессии не найдены** (No sessions found)")
            return
        await self._post_session_picker(chat_id, user_id, rows, search, include_all=include_all, limit=limit)

    async def _post_session_picker(
        self, chat_id: str, user_id: str, rows: list[dict], search: str | None,
        include_all: bool = False, limit: int | None = None,
        *, edit_message_id: str = "",
    ) -> dict | None:
        interaction_id = uuid.uuid4().hex[:12]
        limit = self._sessions_limit if limit is None else limit
        rows = rows[:limit]
        body, keyboard = self._session_picker_card(rows, search, interaction_id, include_all=include_all, limit=limit)
        result = None
        edited = False
        if edit_message_id:
            result = await self._edit_interactive(chat_id, edit_message_id, body, keyboard)
            edited = bool(result.success and result.message_id)
        if not edited:
            result = await self._post_interactive(chat_id, body, keyboard)
        if not result or not result.success or not result.message_id:
            if not edit_message_id:
                await self.send(chat_id, body)
            return None
        record = self._register_interaction(
            "session", interaction_id,
            owner_user_id=str(user_id), chat_id=chat_id, message_id=result.message_id,
            ttl=PICKER_TTL_SECONDS,
        )
        record["rows"] = rows
        record["limit"] = limit
        record["search"] = search
        record["include_all"] = include_all or bool(search)
        if edit_message_id and not edited and result.message_id != edit_message_id:
            await self._remove_picker_message(chat_id, edit_message_id, "🔄 Обновлено")
        return record

    async def _handle_session_callback(
        self, data: str, user_id: str, scoped_chat: str, message_id: str = "",
    ):
        """Handle session pick, refresh and cancel via SEC-01-bound state."""
        parts = data.split(":")
        if len(parts) < 3 or not self._cross_session_allowed(user_id):
            return None
        interaction_id, action = parts[1], parts[2]
        pending = self._session_picker_state.get(interaction_id)
        if not pending or not message_id:
            return None
        index = 0
        if action == "pick":
            if len(parts) != 4 or not parts[3].isdigit():
                return None
            index = int(parts[3])
            if not 1 <= index <= len(pending.get("rows") or []):
                return None
        elif action not in {"refresh", "scope", "cancel"} or len(parts) != 3:
            return None
        if action == "scope" and pending.get("search"):
            # SSP-001: search stays cross-platform; a crafted scope tap is rejected fail-closed.
            return None
        record, _reason = self._consume_interaction(
            "session", interaction_id,
            user_id=user_id, chat_id=scoped_chat, message_id=message_id,
        )
        if record is None:
            return None

        if action == "cancel":
            await self._remove_picker_message(scoped_chat, message_id, "❌ Выбор сессии отменён")
            return None
        if action in {"refresh", "scope"}:
            search = None if action == "scope" else record.get("search")
            target_include_all = (
                not bool(record.get("include_all"))
                if action == "scope"
                else bool(record.get("include_all"))
            )
            target_limit = record.get("limit", self._sessions_limit)
            try:
                fresh = await asyncio.to_thread(
                    self._query_sessions, search, include_all=target_include_all,
                    limit=target_limit,
                )
            except Exception as exc:  # noqa: BLE001 — adapter must not crash
                logger.warning("MAX: session %s failed: %s", action, exc)
                await self._remove_picker_message(scoped_chat, message_id, "⚠️ Не удалось обновить список сессий.")
                await self.send(scoped_chat, "⚠️ Не удалось обновить список сессий. Повторите /sessions.")
                return None
            if fresh:
                updated = await self._post_session_picker(
                    scoped_chat, user_id, fresh, search,
                    include_all=target_include_all,
                    limit=target_limit,
                    edit_message_id=message_id,
                )
                if updated is None:
                    # Restore previous interaction record so the existing picker stays usable.
                    restored = self._register_interaction(
                        "session", interaction_id,
                        owner_user_id=str(user_id), chat_id=scoped_chat, message_id=message_id,
                        ttl=PICKER_TTL_SECONDS,
                    )
                    restored["rows"] = record.get("rows") or []
                    restored["limit"] = target_limit
                    restored["search"] = record.get("search")
                    restored["include_all"] = bool(record.get("include_all"))
            else:
                await self._remove_picker_message(scoped_chat, message_id, "📭 Сессии не найдены")
                await self.send(scoped_chat, "📭 **Сессии не найдены**")
            return None

        row = record["rows"][index - 1]
        session_id = str(row.get("id") or "")
        if not session_id:
            return None
        try:
            first, last, role, tail = await asyncio.to_thread(self._session_context_with_tail, session_id)
        except Exception as exc:  # noqa: BLE001 — context reminder is best-effort
            logger.debug("MAX: session context unavailable: %s", exc)
            first = last = role = ""
            tail = []
        await self._remove_picker_message(scoped_chat, message_id, "✅ Сессия выбрана")
        if hasattr(self, "_active_chat_session"):
            self._active_chat_session[scoped_chat] = session_id
        event = self._session_resume_event(scoped_chat, user_id, session_id, interaction_id)

        try:
            session_key = self._source_session_key(event.source)
        except Exception:  # noqa: BLE001 — callbacks must fail safely on source conversion errors
            session_key = ""

        if hasattr(self, "_clear_panel_reasoning_override"):
            self._clear_panel_reasoning_override(scoped_chat)

        confirmation = self._session_confirmation(row, first, last, role)
        if session_key and hasattr(self, "register_post_delivery_callback"):
            async def _post_card() -> None:
                await self.send(scoped_chat, confirmation)
                await self._send_session_tail(scoped_chat, tail)
                if hasattr(self, "_schedule_status_panel_refresh"):
                    self._schedule_status_panel_refresh(scoped_chat, delay=0.5, force=True)

            self.register_post_delivery_callback(session_key, _post_card)
            event._max_session_confirmation = confirmation
        else:
            await self.send(scoped_chat, confirmation)
            await self._send_session_tail(scoped_chat, tail)
            if hasattr(self, "_schedule_status_panel_refresh"):
                self._schedule_status_panel_refresh(scoped_chat, delay=0.5, force=True)
        return event

    async def _remove_picker_message(self, chat_id: str, message_id: str, fallback: str) -> None:
        """Delete picker; if MAX refuses deletion, neutralise it by editing text."""
        result = await self.delete_message(chat_id, message_id)
        if not getattr(result, "success", False) and fallback:
            await self.edit_message(chat_id, message_id, fallback, finalize=True)

    def _session_confirmation(self, row: dict, first: str, last: str, role: str) -> str:
        source = str(row.get("source") or "?")
        emoji = SOURCE_EMOJI.get(source, "📄")
        title = _clean_text(row.get("title") or "(без названия)", 80)
        stamp = _format_timestamp(row.get("last_active") or row.get("started_at"))
        lines = [
            f"✅ **Активная сессия:** {emoji} {title}",
            f"🕒 `{stamp}` • источник: **{_clean_text(source, 20)}**",
        ]
        if first:
            lines.append(f"\n📌 **Задача:** _«{_clean_text(first, CONTEXT_QUOTE_LIMIT)}»_")
        if last and last != first:
            who = "🤖" if role == "assistant" else "👤"
            lines.append(f"\n{who} **Последнее:** _«{_clean_text(last, CONTEXT_QUOTE_LIMIT)}»_")
        return "\n".join(lines)[:MAX_MESSAGE_LENGTH]

    def _session_resume_event(
        self, scoped_chat: str, user_id: str, session_id: str, interaction_id: str,
    ):
        """Build the internal command that Core routes through normal /resume policy."""
        from gateway.platforms.base import MessageEvent, MessageType

        chat_type = "dm" if scoped_chat.startswith("user:") else "group"
        source = self.build_source(
            chat_id=scoped_chat, chat_name=scoped_chat, chat_type=chat_type,
            user_id=str(user_id), user_name=str(user_id),
        )
        return MessageEvent(
            text=f"/resume --all {session_id}", message_type=MessageType.TEXT,
            source=source, message_id=f"session_pick_{interaction_id}",
        )
