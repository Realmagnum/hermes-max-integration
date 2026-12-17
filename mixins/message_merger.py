"""Optional debounce merger for rapid inbound messages and photo albums (MRG-001–004)."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from gateway.platforms.base import MessageEvent

from .base import MaxBaseMixin

logger = logging.getLogger(__name__)

MESSAGE_MERGE_MAX_MS = 5000
MESSAGE_MERGE_MAX_BATCH = 5
MESSAGE_MERGE_MAX_CHARS = 4000


class MessageMergerMixin(MaxBaseMixin):
    """Coalesce rapid back-to-back inbound MessageEvents per (scoped_chat, user_id)."""

    def _init_message_merger(self) -> None:
        self._merge_buffers: dict[tuple[str, str], dict[str, Any]] = {}
        self._clarify_awaiting_text: dict[tuple[str, str], str] = {}

    @staticmethod
    def _merge_key_for_event(event: MessageEvent) -> tuple[str, str]:
        source = getattr(event, "source", None)
        chat_id = str(getattr(source, "chat_id", "") or "")
        user_id = str(getattr(source, "user_id", "") or "")
        return chat_id, user_id

    def _is_clarify_pending_for_event(
        self, event: MessageEvent, chat_id: str, user_id: str,
    ) -> bool:
        now = self._callback_clock() if hasattr(self, "_callback_clock") else 0.0
        for key in ((chat_id, user_id), (chat_id, "")):
            clarify_id = self._clarify_awaiting_text.get(key)
            if clarify_id:
                core_pending = getattr(self, "_get_core_pending_clarify", None)
                if callable(core_pending) and core_pending(clarify_id) is False:
                    self._clarify_awaiting_text.pop(key, None)
                    continue
                self._clarify_awaiting_text.pop(key, None)
                return True

        clarify_state = getattr(self, "_clarify_state", None) or {}
        for record in clarify_state.values():
            if not isinstance(record, dict):
                continue
            expires_at = record.get("expires_at")
            if expires_at is not None and now and now >= float(expires_at):
                continue
            if str(record.get("chat_id") or "") != chat_id:
                continue
            owner = str(record.get("owner_user_id") or "")
            if not owner or owner == user_id:
                return True

        has_pending = getattr(self, "_has_core_pending_clarify", None)
        if callable(has_pending) and hasattr(self, "_source_session_key"):
            try:
                session_key = self._source_session_key(event.source)
                if session_key and has_pending(session_key):
                    return True
            except Exception as exc:  # noqa: BLE001 — clarify probe must never break ingress
                logger.debug("MAX: clarify pending check failed: %s", exc)
        return False

    def _should_bypass_merge(self, event: MessageEvent) -> bool:
        if int(getattr(self, "_message_merge_ms", 0) or 0) <= 0:
            return True
        chat_id, user_id = self._merge_key_for_event(event)
        if not chat_id:
            return True
        if getattr(event, "internal", False):
            return True
        text = str(getattr(event, "text", "") or "")
        if text.lstrip().startswith("/"):
            return True
        return self._is_clarify_pending_for_event(event, chat_id, user_id)

    def _coalesce_events(self, events: list[MessageEvent]) -> MessageEvent:
        if len(events) == 1:
            return events[0]
        texts = [e.text for e in events if getattr(e, "text", None)]
        merged_text = "\n".join(texts)
        media_urls: list[str] = []
        media_types: list[str] = []
        for ev in events:
            media_urls.extend(getattr(ev, "media_urls", None) or [])
            media_types.extend(getattr(ev, "media_types", None) or [])

        anchor = events[0]
        for ev in events:
            raw = getattr(ev, "raw_message", None)
            if isinstance(raw, dict):
                link = (raw.get("message") or {}).get("link")
                if isinstance(link, dict) and str(link.get("type") or "").strip().lower() == "reply":
                    anchor = ev

        msg_type = (
            self._derive_message_type(merged_text, media_types)
            if hasattr(self, "_derive_message_type")
            else anchor.message_type
        )
        return MessageEvent(
            text=merged_text,
            message_type=msg_type,
            source=anchor.source,
            raw_message=anchor.raw_message,
            message_id=anchor.message_id,
            media_urls=media_urls,
            media_types=media_types,
        )

    def _flush_merge_buffer(self, key: tuple[str, str]) -> bool:
        buf = self._merge_buffers.pop(key, None)
        if not buf:
            return True
        timer = buf.get("timer")
        if timer is not None:
            timer.cancel()
        events: list[MessageEvent] = buf.get("events") or []
        if not events:
            return True
        callbacks = [cb for cb in (buf.get("callbacks") or []) if cb is not None]
        merged = self._coalesce_events(events)
        combined_cb: Callable[[bool], None] | None = None
        if callbacks:
            def _combined(ok: bool, _cbs: list[Callable[[bool], None]] = callbacks) -> None:
                for cb in _cbs:
                    cb(ok)

            combined_cb = _combined
        return self._enqueue_event_direct(merged, on_complete=combined_cb)

    def _merge_or_enqueue(
        self,
        event: MessageEvent,
        *,
        on_complete: Callable[[bool], None] | None = None,
    ) -> bool:
        key = self._merge_key_for_event(event)
        if self._should_bypass_merge(event):
            if key in self._merge_buffers:
                self._flush_merge_buffer(key)
            return self._enqueue_event_direct(event, on_complete=on_complete)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if key in self._merge_buffers:
                self._flush_merge_buffer(key)
            return self._enqueue_event_direct(event, on_complete=on_complete)

        buf = self._merge_buffers.get(key)
        if buf is not None and buf["events"]:
            # MRG-003: never grow a batch past the char cap; flush what is buffered first
            # so the merged text stays <= 4000 unless a single message is already longer.
            prospective = [e.text for e in buf["events"] if getattr(e, "text", None)]
            if getattr(event, "text", None):
                prospective.append(event.text)
            if sum(len(t) for t in prospective) + max(0, len(prospective) - 1) > MESSAGE_MERGE_MAX_CHARS:
                self._flush_merge_buffer(key)
                buf = None
        if buf is None:
            buf = {"events": [], "callbacks": [], "timer": None}
            self._merge_buffers[key] = buf
        elif buf.get("timer") is not None:
            buf["timer"].cancel()
            buf["timer"] = None

        buf["events"].append(event)
        buf["callbacks"].append(on_complete)

        non_empty_texts = [e.text for e in buf["events"] if getattr(e, "text", None)]
        combined_chars = sum(len(t) for t in non_empty_texts) + max(0, len(non_empty_texts) - 1)
        if len(buf["events"]) >= MESSAGE_MERGE_MAX_BATCH or combined_chars >= MESSAGE_MERGE_MAX_CHARS:
            return self._flush_merge_buffer(key)

        delay = int(self._message_merge_ms) / 1000.0
        buf["timer"] = loop.call_later(delay, self._flush_merge_buffer, key)
        return True

    def _cancel_merge_buffers(self) -> None:
        if not hasattr(self, "_merge_buffers"):  # partially initialised adapter
            return
        for key in list(self._merge_buffers):
            buf = self._merge_buffers.pop(key, None)
            if not buf:
                continue
            timer = buf.get("timer")
            if timer is not None:
                timer.cancel()
            for cb in buf.get("callbacks") or []:
                if cb is not None:
                    cb(False)
        getattr(self, "_clarify_awaiting_text", {}).clear()
