"""Owner-only interactive /maxsettings runtime panel (MST-001–004)."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from .base import MaxBaseMixin

logger = logging.getLogger(__name__)

MAX_SETTINGS_TTL_SECONDS = 900.0
TABLE_LAYOUT_CYCLE = ("auto", "table", "cards")
_MAX_SETTINGS_ACTIONS = frozenset({
    "table_image",
    "table_layout",
    "voice_after_text",
    "resume_tail",
    "sessions_all",
    "close",
})


class SettingsPanelMixin(MaxBaseMixin):
    """Owner-only in-chat runtime settings card edited in place via PUT /messages."""

    def _max_settings_allowed(self, user_id: str | None) -> bool:
        """Authorize /maxsettings for configured owners, fail-closed on open bots."""
        uid = str(user_id or "").strip()
        if not uid:
            return False
        owners = getattr(self, "_cross_session_users", None) or set()
        return uid in {str(owner) for owner in owners}

    def _max_settings_snapshot(self) -> dict[str, Any]:
        return {
            "table_image": bool(getattr(self, "_table_as_image", False)),
            "table_layout": str(getattr(self, "_table_layout", "auto") or "auto"),
            "voice_after_text": bool(getattr(self, "_voice_after_text", False)),
            "resume_tail": bool(getattr(self, "_sessions_resume_full_tail", True)),
            "sessions_all": bool(getattr(self, "_sessions_default_all", False)),
        }

    def _restore_max_settings_snapshot(self, snap: dict[str, Any]) -> None:
        self._table_as_image = bool(snap["table_image"])
        self._table_layout = str(snap["table_layout"])
        self._voice_after_text = bool(snap["voice_after_text"])
        self._sessions_resume_full_tail = bool(snap["resume_tail"])
        self._sessions_default_all = bool(snap["sessions_all"])

    def _apply_max_setting_action(self, action: str) -> None:
        if action == "table_image":
            new_val = not bool(getattr(self, "_table_as_image", False))
            self._table_as_image = new_val
            table_dir = getattr(self, "_table_image_dir", None)
            if new_val and table_dir is not None:
                try:
                    table_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                except OSError as exc:
                    logger.debug("MAX: could not create table_image_dir %s: %s", table_dir, exc)
        elif action == "table_layout":
            curr = str(getattr(self, "_table_layout", "auto") or "auto").lower()
            idx = TABLE_LAYOUT_CYCLE.index(curr) if curr in TABLE_LAYOUT_CYCLE else -1
            self._table_layout = TABLE_LAYOUT_CYCLE[(idx + 1) % len(TABLE_LAYOUT_CYCLE)]
        elif action == "voice_after_text":
            self._voice_after_text = not bool(getattr(self, "_voice_after_text", False))
        elif action == "resume_tail":
            self._sessions_resume_full_tail = not bool(getattr(self, "_sessions_resume_full_tail", True))
        elif action == "sessions_all":
            self._sessions_default_all = not bool(getattr(self, "_sessions_default_all", False))

    def _max_settings_card(self, interaction_id: str) -> tuple[str, list[list[dict[str, str]]]]:
        snap = self._max_settings_snapshot()
        def _flag(v: bool) -> str:
            return "✅ Вкл" if v else "❌ Выкл"

        lines = [
            "⚙️ **Настройки MAX (runtime)**",
            "",
            f"• Таблицы картинкой: {_flag(snap['table_image'])}",
            f"• Макет таблиц: `{snap['table_layout']}`",
            f"• Голос после текста: {_flag(snap['voice_after_text'])}",
            f"• Хвост 2 сообщ. при `/sessions`: {_flag(snap['resume_tail'])}",
            f"• `/sessions` все платформы: {_flag(snap['sessions_all'])}",
            "",
            "_Изменения действуют до перезапуска gateway; `.env` не изменяется._",
        ]
        keyboard = [
            [{"type": "callback",
              "text": f"{'✅' if snap['table_image'] else '❌'} Таблицы картинкой",
              "payload": f"maxcfg:{interaction_id}:table_image"}],
            [{"type": "callback",
              "text": f"📐 Макет таблиц: {snap['table_layout']}",
              "payload": f"maxcfg:{interaction_id}:table_layout"}],
            [{"type": "callback",
              "text": f"{'✅' if snap['voice_after_text'] else '❌'} Голос после текста",
              "payload": f"maxcfg:{interaction_id}:voice_after_text"}],
            [{"type": "callback",
              "text": f"{'✅' if snap['resume_tail'] else '❌'} Хвост при /sessions",
              "payload": f"maxcfg:{interaction_id}:resume_tail"}],
            [{"type": "callback",
              "text": f"{'✅' if snap['sessions_all'] else '❌'} /sessions: все платформы",
              "payload": f"maxcfg:{interaction_id}:sessions_all"}],
            [{"type": "callback",
              "text": "❌ Закрыть",
              "payload": f"maxcfg:{interaction_id}:close"}],
        ]
        return "\n".join(lines), keyboard

    async def _handle_max_settings_command(self, scoped_chat: str, user_id: str = "") -> None:
        """Open the owner-only interactive /maxsettings panel."""
        if not self._max_settings_allowed(user_id):
            logger.warning("MAX: /maxsettings denied for user=%r chat=%r", user_id, scoped_chat)
            await self.send(
                scoped_chat,
                "⛔ Панель `/maxsettings` доступна только владельцу бота.",
                voice_after_text=False,
            )
            return
        iid = uuid.uuid4().hex[:12]
        text, keyboard = self._max_settings_card(iid)
        result = await self._post_interactive(scoped_chat, text, keyboard)
        if result.success and result.message_id:
            self._register_interaction(
                "maxcfg", iid,
                owner_user_id=str(user_id),
                chat_id=scoped_chat,
                message_id=result.message_id,
                ttl=MAX_SETTINGS_TTL_SECONDS,
            )
        else:
            await self.send(scoped_chat, text, voice_after_text=False)

    async def _handle_max_settings_callback(
        self, data: str, user_id: str, scoped_chat: str, message_id: str = "",
    ) -> None:
        """Handle maxcfg:<interaction_id>:<action> inline button taps."""
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "maxcfg":
            return
        interaction_id, action = parts[1], parts[2]
        if action not in _MAX_SETTINGS_ACTIONS or not self._max_settings_allowed(user_id) or not message_id:
            return
        record, _reason = self._consume_interaction(
            "maxcfg", interaction_id,
            user_id=user_id, chat_id=scoped_chat, message_id=message_id,
        )
        if record is None:
            return

        if action == "close":
            await self._remove_picker_message(scoped_chat, message_id, "⚙️ Панель настроек закрыта.")
            return

        prev_snap = self._max_settings_snapshot()
        self._apply_max_setting_action(action)
        new_iid = uuid.uuid4().hex[:12]
        text, keyboard = self._max_settings_card(new_iid)

        edit_result = await self._edit_interactive(scoped_chat, message_id, text, keyboard)
        if edit_result.success:
            self._register_interaction(
                "maxcfg", new_iid,
                owner_user_id=str(user_id),
                chat_id=scoped_chat,
                message_id=message_id,
                ttl=MAX_SETTINGS_TTL_SECONDS,
            )
            return

        post_result = await self._post_interactive(scoped_chat, text, keyboard)
        if post_result.success and post_result.message_id:
            self._register_interaction(
                "maxcfg", new_iid,
                owner_user_id=str(user_id),
                chat_id=scoped_chat,
                message_id=post_result.message_id,
                ttl=MAX_SETTINGS_TTL_SECONDS,
            )
            if post_result.message_id != message_id:
                await self.delete_message(scoped_chat, message_id)
            return

        # Double failure: keep existing panel alive and roll back attribute change.
        self._restore_max_settings_snapshot(prev_snap)
        self._register_interaction(
            "maxcfg", interaction_id,
            owner_user_id=str(user_id),
            chat_id=scoped_chat,
            message_id=message_id,
            ttl=MAX_SETTINGS_TTL_SECONDS,
        )
