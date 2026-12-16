from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx
from gateway.platforms.base import SendResult

from .base import MaxBaseMixin, check_max_json_response

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────

MAX_API_BASE = "https://platform-api2.max.ru"
MAX_MESSAGE_LENGTH = 4000


class ButtonsMixin(MaxBaseMixin):
    """
    Mixin for interactive buttons and forms logic.

    Sending side of the inline-keyboard flow: chat actions, interactive
    posts, plain button rows, exec-approval / slash-confirm / clarify
    prompts. Callback PRESS handling stays in adapter.py (_on_callback).
    """

    async def send_typing(self, chat_id: str, metadata=None) -> None:
        """Send typing indicator (delegates to send_action)."""
        if metadata is not None:
            await self.send_action(chat_id, "typing", metadata=metadata)
        else:
            await self.send_action(chat_id, "typing")

    async def stop_typing(self, chat_id: str, metadata=None) -> None:
        """Clear typing indicator (delegates to send_action with typing_off)."""
        if metadata is not None:
            await self.send_action(chat_id, "typing_off", metadata=metadata)
        else:
            await self.send_action(chat_id, "typing_off")

    async def send_action(self, chat_id: str, action: str = "typing", metadata=None) -> None:
        """Send a chat action indicator. Best-effort (silent on failure).

        Supported actions (mapped to MAX API):
          typing / typing_on  — показать «печатает»
          typing_off          — скрыть «печатает»
          sending_photo       — отправляет фото
          sending_video       — отправляет видео
          sending_audio       — отправляет аудио / записывает голосовое
          sending_file        — отправляет файл / документ
          read                — отметить как прочитано

        Args:
            chat_id: Scoped chat ID (e.g. 'chat:123' or 'user:456').
            action: Action type string from the list above.
            metadata: Optional platform-specific context (ignored for MAX).
        """
        if not self._http_client:
            return

        # Normalise action name to MAX API format
        action_map = {
            "typing": "typing_on",
            "typing_on": "typing_on",
            "typing_off": "typing_off",
            "sending_photo": "sending_photo",
            "sending_image": "sending_photo",
            "photo": "sending_photo",
            "image": "sending_photo",
            "upload_photo": "sending_photo",
            "upload_image": "sending_photo",
            "sending_video": "sending_video",
            "video": "sending_video",
            "upload_video": "sending_video",
            "sending_audio": "sending_audio",
            "audio": "sending_audio",
            "voice": "sending_audio",
            "record_audio": "sending_audio",
            "recording_audio": "sending_audio",
            "record_voice": "sending_audio",
            "recording_voice": "sending_audio",
            "upload_audio": "sending_audio",
            "sending_file": "sending_file",
            "file": "sending_file",
            "document": "sending_file",
            "sending_document": "sending_file",
            "upload_file": "sending_file",
            "upload_document": "sending_file",
            "read": "read",
            "mark_read": "read",
        }
        api_action = action_map.get(action.lower().strip(), "typing_on")

        target_id = self._resolve_chat_id(chat_id)
        if not target_id:
            return

        # Goes through the recovery path on purpose: the typing indicator runs
        # BEFORE send() in a typical reply, so a dead pool is usually hit here
        # first. Swallowing that failure without marking the client would make
        # the following send() eat the same 30 s timeout.
        client = self._http_client
        if client is None:
            return
        try:
            client = await self._ensure_http_client()
            await client.post(
                f"{MAX_API_BASE}/chats/{target_id}/actions",
                json={"action": api_action},
                timeout=httpx.Timeout(3.0),
            )
        except Exception as exc:  # noqa: BLE001 — adapter must not crash on transport/API errors
            self._note_transport_failure(exc, client)
            logger.debug("MAX: send_action failed for chat %s (target %s): %s", chat_id, target_id, exc)

    async def _post_interactive(
        self, chat_id: str, text: str, buttons: list[list[dict[str, str]]],
        reply_to: str | None = None,
        *,
        priority: str = "normal",
    ) -> SendResult:
        """Send a message with inline keyboard buttons.

        MAX inline_keyboard format:
          attachments: [{
            type: "inline_keyboard",
            payload: { buttons: [[{type: "callback", text: "...", payload: "..."}]] }
          }]
        """
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        params = self._apply_link_preview_param(self._resolve_recipient_params(chat_id))

        body: dict[str, Any] = {
            "text": text[:MAX_MESSAGE_LENGTH],
            "format": "markdown",
            "attachments": [{
                "type": "inline_keyboard",
                "payload": {"buttons": buttons},
            }],
        }
        if self._is_quiet_hours():
            body["notify"] = False
        if reply_to:
            body["link"] = {"type": "REPLY", "mid": reply_to}

        client = self._http_client
        try:
            limiter = getattr(self, "_rate_limiter", None)
            if limiter is not None:
                await limiter.acquire(chat_id, priority=priority)
            client = await self._ensure_http_client()
            resp = await client.post(
                f"{MAX_API_BASE}/messages", params=params, json=body,
            )
            resp.raise_for_status()
            d = check_max_json_response(resp.json())
            rec = d.get("message", {}).get("recipient", {})
            resp_cid = rec.get("chat_id")
            resp_uid = rec.get("user_id") or params.get("user_id")
            if resp_cid and resp_uid:
                self._remember_dm(resp_cid, resp_uid)
            mid = str((d.get("message", {}).get("body", {}) or {}).get("mid", ""))
            return SendResult(success=True, message_id=mid, raw_response=d)
        except Exception as e:  # noqa: BLE001 — adapter must not crash on transport/API errors
            self._note_transport_failure(e, client)
            logger.error("MAX: interactive send failed: %s: %s", type(e).__name__, e)
            return SendResult(success=False, error="Interactive send failed (see logs)")

    async def _edit_interactive(
        self, chat_id: str, message_id: str, text: str, buttons: list[list[dict[str, str]]],
        *,
        priority: str = "normal",
    ) -> SendResult:
        """Edit an existing interactive message in place with updated text and inline keyboard."""
        if not self._http_client or not message_id:
            return SendResult(success=False, error="Not connected or missing message_id")

        body: dict[str, Any] = {
            "text": text[:MAX_MESSAGE_LENGTH],
            "format": "markdown",
            "attachments": [{
                "type": "inline_keyboard",
                "payload": {"buttons": buttons},
            }],
        }
        if self._is_quiet_hours():
            body["notify"] = False
        client = self._http_client
        try:
            limiter = getattr(self, "_rate_limiter", None)
            if limiter is not None:
                await limiter.acquire(chat_id, priority=priority)
            client = await self._ensure_http_client()
            resp = await client.put(
                f"{MAX_API_BASE}/messages",
                params={"message_id": message_id},
                json=body,
            )
            resp.raise_for_status()
            d = check_max_json_response(resp.json() if hasattr(resp, "json") else {})
            return SendResult(success=True, message_id=message_id, raw_response=d)
        except Exception as e:  # noqa: BLE001 — adapter must not crash on transport/API errors
            self._note_transport_failure(e, client)
            logger.debug("MAX: interactive edit failed for %s: %s: %s", message_id, type(e).__name__, e)
            return SendResult(success=False, error="Interactive edit failed (see logs)")

    async def send_buttons(
        self, chat_id: str, text: str,
        buttons: list[dict[str, str]],
        reply_to: str | None = None,
    ) -> SendResult:
        """Send a message with inline buttons of ANY type.

        Reuses _post_interactive, which accepts all MAX button types.
        Each button dict may include an optional "label" key with the
        full description text for the fallback in the message body.
        If "label" is omitted, "text" is used for both.

          - callback  → {"type": "callback", "text": "...", "payload": "...", "label": "..."}
          - link      → {"type": "link", "text": "...", "url": "...", "label": "..."}
          - message   → {"type": "message", "text": "...", "payload": "...", "label": "..."}
          - request_contact → {"type": "request_contact", "text": "...", "label": "..."}
          - request_geo_location → {"type": "request_geo_location", "text": "...", "label": "..."}

        Features:
        - One button per row (full width)
        - Buttons auto-numbered when 3+
        - Button text duplicated in the message body as fallback
          (MAX mobile may truncate button text visually; the "label"
           field provides the full description that always stays readable)

        Example:
            await adapter.send_buttons(
                chat_id="chat:123",
                text="Выберите тариф:",
                buttons=[
                    {"type": "callback", "text": "Базовый", "label": "Базовый — 500₽/мес, 10GB", "payload": "basic"},
                    {"type": "callback", "text": "Стандарт", "label": "Стандарт — 1000₽/мес, 50GB", "payload": "std"},
                ],
            )
        """
        # Number buttons if 3+ for clarity
        numbered = len(buttons) >= 3

        # Build keyboard (one button per row)
        limited = buttons[:10]  # MAX API limit ~10 buttons per message
        keyboard: list[list[dict[str, str]]] = []
        for i, btn in enumerate(limited, 1):
            b = dict(btn)
            # Remove label from the button payload (MAX API doesn't use it)
            b.pop("label", None)
            if numbered:
                prefix = f"{i}. "
                if not b.get("text", "").startswith(prefix):
                    b["text"] = f"{prefix}{b['text']}"
            keyboard.append([b])

        # Build fallback text from full labels (untruncated)
        fallback_lines: list[str] = []
        for i, btn in enumerate(limited, 1):
            desc = btn.get("label") or btn.get("text", "")
            if numbered:
                fallback_lines.append(f"{i}. {desc}")
            else:
                fallback_lines.append(f"• {desc}")
        fallback_text = "\n".join(fallback_lines)

        full_text = f"{text}\n\n{fallback_text}" if fallback_lines else text
        if len(full_text) > MAX_MESSAGE_LENGTH - 200:
            full_text = full_text[:MAX_MESSAGE_LENGTH - 200]

        return await self._post_interactive(chat_id, full_text, keyboard, reply_to=reply_to)

    async def _send_exec_approval_prompt(self, prompt) -> SendResult:
        """Render Core's approved text and action set as owner-bound buttons."""
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        approval_id = uuid.uuid4().hex[:12]
        buttons = [
            {"type": "callback", "text": label, "payload": f"exec:{choice}:{approval_id}"}
            for label, choice, _style in prompt.actions
        ]
        rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
        result = await self._post_interactive(
            prompt.chat_id, prompt.text, rows,
            reply_to=(prompt.metadata or {}).get("reply_to_message_id"),
            priority="critical",
        )
        if result.success:
            record = self._register_interaction(
                "exec", approval_id,
                session_key=prompt.session_key,
                owner_user_id=self._resolve_interaction_owner(
                    prompt.session_key, prompt.chat_id, prompt.metadata,
                ),
                chat_id=prompt.chat_id,
                message_id=result.message_id,
            )
            record["allowed_choices"] = prompt.choices
        return result

    async def send_slash_confirm(
        self,
        chat_id: str,
        title: str,
        message: str,
        session_key: str,
        confirm_id: str,
        metadata: dict[str, Any] | None = None,
        *args,
        **kwargs,
    ) -> SendResult:
        """Render a 3-button slash-command confirmation prompt.

        Buttons: Approve Once / Always Approve / Cancel.
        Mirrors Telegram's send_slash_confirm.
        """
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        text = f"**{title}**\n\n{message}"[:MAX_MESSAGE_LENGTH]
        reply_to = (metadata or {}).get("reply_to_message_id") if metadata else None

        buttons = [[
            {"type": "callback", "text": "✅ Approve Once", "payload": f"sc:once:{confirm_id}"},
            {"type": "callback", "text": "🔒 Always", "payload": f"sc:always:{confirm_id}"},
            {"type": "callback", "text": "❌ Cancel", "payload": f"sc:cancel:{confirm_id}"},
        ]]

        result = await self._post_interactive(chat_id, text, buttons, reply_to=reply_to)
        if result.success:
            # SEC-01: owner/chat/message binding + TTL.
            self._register_interaction(
                "sc", confirm_id,
                session_key=session_key,
                owner_user_id=self._resolve_interaction_owner(
                    session_key, chat_id, metadata,
                ),
                chat_id=chat_id,
                message_id=result.message_id,
            )
        return result

    async def send_clarify(
        self,
        chat_id: str,
        question: str,
        choices: list | None,
        clarify_id: str,
        session_key: str,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Send a clarify prompt with inline choice buttons.

        Each choice becomes a callback button. The last button is always
        "Other…" for free-text input.
        """
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        reply_to = (metadata or {}).get("reply_to_message_id") if metadata else None

        if choices and len(choices) > 0:
            # Give every choice the full row width so longer labels remain readable.
            buttons: list[list[dict[str, str]]] = []
            for i, choice in enumerate(choices):
                btn_text = str(choice)[:40]
                if len(str(choice)) > 40:
                    btn_text = btn_text[:37] + "..."
                buttons.append([{
                    "type": "callback",
                    "text": btn_text,
                    "payload": f"clarify:{clarify_id}:{i}",
                }])
            # Add "Other…" button
            buttons.append([{
                "type": "callback",
                "text": "💬 Other…",
                "payload": f"clarify:{clarify_id}:other",
            }])

            text = f"**{question}**"[:MAX_MESSAGE_LENGTH]
            result = await self._post_interactive(chat_id, text, buttons, reply_to=reply_to)
            if result.success:
                if not result.message_id:
                    return SendResult(success=False, error="Clarify message ID was not confirmed")
                # Bind the exact offered choices to this message before accepting callbacks.
                self._register_interaction(
                    "clarify", clarify_id,
                    session_key=session_key,
                    owner_user_id=self._resolve_interaction_owner(
                        session_key, chat_id, metadata,
                    ),
                    chat_id=chat_id,
                    message_id=result.message_id,
                )["choices"] = list(choices)
            return result
        else:
            # Open-ended — just send the question as plain text (not "the reply": no voice)
            result = await self.send(
                chat_id, question, reply_to=reply_to, metadata=metadata, voice_after_text=False,
            )
            if result.success and hasattr(self, "_clarify_awaiting_text"):
                owner = self._resolve_interaction_owner(session_key, chat_id, metadata)
                self._clarify_awaiting_text[(str(chat_id), str(owner))] = clarify_id
            return result
