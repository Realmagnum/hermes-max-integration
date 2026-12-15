from __future__ import annotations

import logging
import time
from typing import Any

from gateway.platforms.base import MessageEvent, SendResult

from .base import MaxBaseMixin

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 4000
MODEL_PICKER_TTL_SECONDS = 900.0


class ModelPickerMixin(MaxBaseMixin):
    """Interactive two-step /model picker with in-place editing and safe fallback."""

    async def _handle_model_callback(
        self,
        data: str,
        user_id: str,
        raw_payload: dict[str, Any],
        scoped_chat: str,
        message_id: str = "",
    ) -> MessageEvent | None:
        """Route a model-picker callback within its already-derived scope.

        ``scoped_chat`` is calculated by ``_on_callback`` from the recipient's
        explicit ``chat_type``. Do not infer DM/group from the presence of a
        service ``chat_id``: MAX dialogs also carry one.
        """
        if not scoped_chat:
            return None

        state = self._model_picker_state.get(scoped_chat)
        if not state:
            return None
        now = time.monotonic()
        expires_at = state.get("expires_at")
        if expires_at is not None and now >= float(expires_at):
            self._model_picker_state.pop(scoped_chat, None)
            return None
        updated = float(state.get("updated_at", state.get("created_at", now)))
        if now - updated > MODEL_PICKER_TTL_SECONDS:
            self._model_picker_state.pop(scoped_chat, None)
            return None
        owner = str(state.get("owner_user_id") or "")
        if not owner or owner != str(user_id):
            return None
        expected_message = str(state.get("model_msg_id") or state.get("provider_msg_id") or "")
        if not message_id or not expected_message or message_id != expected_message:
            return None
        state["updated_at"] = now

        parts = data.split(":", 3)

        if len(parts) >= 3 and parts[1] == "provider":
            provider_slug = parts[2]
            state = self._model_picker_state.get(scoped_chat)
            msg_id = state.get("provider_msg_id", "") if state else ""
            await self._on_model_provider_selected(scoped_chat, provider_slug, msg_id)
            return None

        if len(parts) >= 4 and parts[1] == "page":
            provider_slug = parts[2]
            try:
                page = int(parts[3])
            except ValueError:
                page = 0
            state = self._model_picker_state.get(scoped_chat)
            if state:
                await self._on_model_page_selected(scoped_chat, provider_slug, page)
            return None

        if len(parts) >= 3 and parts[1] == "pick":
            model_id = parts[2]
            provider_slug = parts[3] if len(parts) >= 4 else ""
            if provider_slug:
                return await self._on_model_picked(scoped_chat, model_id, provider_slug, user_id)

        if data == "model:back":
            await self._on_model_back(scoped_chat, user_id)
            return None

        if data == "model:cancel":
            await self._on_model_cancel(scoped_chat, user_id)
            return None

        logger.warning("MAX: unhandled model callback: %s", data)
        return None

    async def send_model_picker(
        self,
        chat_id: str,
        providers: list,
        current_model: str,
        current_provider: str,
        session_key: str,
        on_model_selected,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Send an interactive model picker with callback buttons.

        Two steps:
        1. Show provider list -> tap provider -> show its models
        2. Show model list -> tap model -> call on_model_selected
        """
        if not self._http_client:
            return SendResult(success=False, error="Not connected")

        picker_scope = str(chat_id)
        owner = self._model_picker_owner(picker_scope, metadata, session_key)
        if not owner:
            return SendResult(success=False, error="Model picker requester is unknown")

        try:
            from hermes_cli.providers import get_label
        except ImportError:
            def get_label(slug: str) -> str:
                return slug

        provider_label = get_label(current_provider)
        text = (
            f"⚙ **Model Configuration**\n\n"
            f"Current: `{current_model or 'unknown'}` ({provider_label})\n\n"
            f"Select a provider:"
        )[:MAX_MESSAGE_LENGTH]

        buttons: list[list[dict[str, str]]] = []
        row: list[dict[str, str]] = []
        for p in providers[:20]:
            slug = p.get("slug", "")
            name = str(p.get("name", slug))[:38]
            tag = " ✅" if p.get("is_current") else ""
            btn_text = f"{name}{tag}"[:40]
            row.append({
                "type": "callback",
                "text": btn_text,
                "payload": f"model:provider:{slug}",
            })
            if len(row) >= 2:
                buttons.append(row)
                row = []
        if row:
            buttons.append(row)

        buttons.append([{
            "type": "callback",
            "text": "🔴 Cancel",
            "payload": "model:cancel",
        }])

        reply_to = (metadata or {}).get("reply_to_message_id") if metadata else None
        result = await self._post_interactive(chat_id, text, buttons, reply_to=reply_to)
        if result.success:
            if not result.message_id:
                return SendResult(success=False, error="Model picker message ID was not confirmed")
            self._model_picker_state[picker_scope] = {
                "provider_msg_id": result.message_id,
                "providers": providers,
                "session_key": session_key,
                "on_model_selected": on_model_selected,
                "current_model": current_model,
                "current_provider": current_provider,
                "owner_user_id": owner,
                "created_at": (created_at := time.monotonic()),
                "updated_at": created_at,
                "expires_at": created_at + MODEL_PICKER_TTL_SECONDS,
            }
        return result

    async def _on_model_provider_selected(
        self, chat_id: str, provider_slug: str, message_id: str, page: int = 0, is_pagination: bool = False
    ) -> None:
        """Step 2: Show models for the selected provider (with pagination)."""
        state = self._model_picker_state.get(str(chat_id))
        if not state:
            return

        providers = state.get("providers", [])
        provider = next((p for p in providers if p.get("slug") == provider_slug), None)
        if not provider:
            return

        all_models = provider.get("models", [])
        provider_name = provider.get("name", provider_slug)

        PAGE_SIZE = 10
        total_pages = max(1, (len(all_models) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        start = page * PAGE_SIZE
        models = all_models[start:start + PAGE_SIZE]

        # Preserve previous page/provider state in case both edit and fallback send fail (PCK-003).
        prev_provider = state.get("selected_provider")
        prev_page = state.get("model_page")
        prev_total_pages = state.get("model_total_pages")

        state["selected_provider"] = provider_slug
        state["model_page"] = page
        state["model_total_pages"] = total_pages
        self._model_picker_state[str(chat_id)] = state

        page_info = f" (стр. {page + 1}/{total_pages})" if total_pages > 1 else ""
        text = (
            f"⚙ **{provider_name}** models{page_info}\n\n"
            f"Select a model:"
        )[:MAX_MESSAGE_LENGTH]

        buttons: list[list[dict[str, str]]] = []
        for m in models:
            name = str(m)[:38]
            is_current = (
                state.get("current_model") == m
                and state.get("current_provider") == provider_slug
            )
            label = f"{'✅ ' if is_current else ''}{name}"[:40]
            buttons.append([{
                "type": "callback",
                "text": label,
                "payload": f"model:pick:{m}:{provider_slug}",
            }])

        if total_pages > 1:
            nav_row: list[dict[str, str]] = []
            if page > 0:
                nav_row.append({
                    "type": "callback",
                    "text": "◀️ Prev",
                    "payload": f"model:page:{provider_slug}:{page - 1}",
                })
            if page < total_pages - 1:
                nav_row.append({
                    "type": "callback",
                    "text": "Next ▶️",
                    "payload": f"model:page:{provider_slug}:{page + 1}",
                })
            if nav_row:
                buttons.append(nav_row)

        buttons.append([{
            "type": "callback",
            "text": "🔙 Back to providers",
            "payload": "model:back",
        }])
        buttons.append([{
            "type": "callback",
            "text": "🔴 Cancel",
            "payload": "model:cancel",
        }])

        # PCK-002 / PCK-003: edit active picker message in place; on failure, send-before-delete
        # and roll back state if both edit and fallback send fail so the existing picker survives.
        old_msg_id = (
            state.get("model_msg_id", "") if is_pagination
            else (state.get("provider_msg_id", "") or state.get("model_msg_id", ""))
        )
        edited = False
        if old_msg_id:
            edit_result = await self._edit_interactive(chat_id, old_msg_id, text, buttons)
            if edit_result.success:
                edited = True
                state["model_msg_id"] = old_msg_id
                if not is_pagination:
                    state["provider_msg_id"] = ""
                self._model_picker_state[str(chat_id)] = state

        if not edited:
            post_result = await self._post_interactive(chat_id, text, buttons)
            if post_result.success and post_result.message_id:
                state["model_msg_id"] = post_result.message_id
                if not is_pagination:
                    state["provider_msg_id"] = ""
                self._model_picker_state[str(chat_id)] = state
                if old_msg_id and old_msg_id != post_result.message_id:
                    await self.delete_message(chat_id, old_msg_id)
            else:
                if prev_provider is None:
                    state.pop("selected_provider", None)
                else:
                    state["selected_provider"] = prev_provider
                if prev_page is None:
                    state.pop("model_page", None)
                else:
                    state["model_page"] = prev_page
                if prev_total_pages is None:
                    state.pop("model_total_pages", None)
                else:
                    state["model_total_pages"] = prev_total_pages
                self._model_picker_state[str(chat_id)] = state

    async def _on_model_page_selected(
        self, chat_id: str, provider_slug: str, page: int
    ) -> None:
        """Handle page navigation in model picker."""
        state = self._model_picker_state.get(str(chat_id))
        if not state:
            return

        model_msg_id = state.get("model_msg_id", "")
        if not model_msg_id:
            await self._on_model_provider_selected(chat_id, provider_slug, "", page)
            return

        await self._on_model_provider_selected(chat_id, provider_slug, model_msg_id, page, is_pagination=True)

    async def _on_model_picked(
        self, chat_id: str, model_id: str, provider_slug: str, user_id: str,
    ) -> MessageEvent | None:
        """Step 3: Model selected — call on_model_selected callback."""
        state = self._model_picker_state.pop(str(chat_id), None)
        if not state:
            return None

        model_msg_id = state.get("model_msg_id", "")
        if model_msg_id:
            await self.delete_message(chat_id, model_msg_id)

        provider_msg_id = state.get("provider_msg_id", "")
        if provider_msg_id:
            await self.delete_message(chat_id, provider_msg_id)

        on_model_selected = state.get("on_model_selected")
        if not on_model_selected:
            return None

        try:
            result_text = await on_model_selected(chat_id, model_id, provider_slug)
        except Exception as e:  # noqa: BLE001 — adapter must not crash on transport/API errors
            result_text = f"❌ Error switching model: {e}"

        await self.send(chat_id, result_text)
        if hasattr(self, "_schedule_status_panel_refresh"):
            self._schedule_status_panel_refresh(str(chat_id), delay=0.5, force=True)
        return None

    async def _on_model_back(self, chat_id: str, user_id: str) -> None:
        """Go back to provider selection."""
        state = self._model_picker_state.get(str(chat_id))
        if not state:
            return

        from hermes_cli.providers import get_label as _get_label

        providers = state.get("providers", [])
        current_provider = state.get("current_provider", "")
        current_model = state.get("current_model", "")

        try:
            provider_label = _get_label(current_provider)
        except Exception:  # noqa: BLE001 — adapter must not crash on transport/API errors
            provider_label = current_provider

        text = (
            f"⚙ **Model Configuration**\n\n"
            f"Current: `{current_model or 'unknown'}` ({provider_label})\n\n"
            f"Select a provider:"
        )[:MAX_MESSAGE_LENGTH]

        buttons: list[list[dict[str, str]]] = []
        row: list[dict[str, str]] = []
        for p in providers[:20]:
            slug = p.get("slug", "")
            name = p.get("name", slug)[:38]
            tag = " ✅" if p.get("is_current") else ""
            row.append({
                "type": "callback",
                "text": f"{name}{tag}"[:40],
                "payload": f"model:provider:{slug}",
            })
            if len(row) >= 2:
                buttons.append(row)
                row = []
        if row:
            buttons.append(row)

        buttons.append([{
            "type": "callback",
            "text": "🔴 Cancel",
            "payload": "model:cancel",
        }])

        logger.info("MAX model picker (back): updating %d providers from state, %d button rows", len(providers[:20]), len(buttons))

        # PCK-002 / PCK-003: edit active picker message in place; fallback to send-before-delete.
        model_msg_id = state.get("model_msg_id", "")
        provider_msg_id = state.get("provider_msg_id", "")
        active_msg_id = model_msg_id or provider_msg_id
        if active_msg_id:
            edit_result = await self._edit_interactive(chat_id, active_msg_id, text, buttons)
            if edit_result.success:
                state["provider_msg_id"] = active_msg_id
                state["model_msg_id"] = ""
                self._model_picker_state[str(chat_id)] = state
                other_id = provider_msg_id if active_msg_id == model_msg_id else ""
                if other_id and other_id != active_msg_id:
                    await self.delete_message(chat_id, other_id)
                return

        result = await self._post_interactive(chat_id, text, buttons)
        if result.success and result.message_id:
            state["provider_msg_id"] = result.message_id
            state["model_msg_id"] = ""
            self._model_picker_state[str(chat_id)] = state
            for old_id in (model_msg_id, provider_msg_id):
                if old_id and old_id != result.message_id:
                    await self.delete_message(chat_id, old_id)

    async def _on_model_cancel(self, chat_id: str, user_id: str) -> None:
        """Cancel model picker: delete all messages and clear state."""
        state = self._model_picker_state.pop(str(chat_id), None)
        if not state:
            return

        model_msg_id = state.get("model_msg_id", "")
        if model_msg_id:
            await self.delete_message(chat_id, model_msg_id)

        provider_msg_id = state.get("provider_msg_id", "")
        if provider_msg_id:
            await self.delete_message(chat_id, provider_msg_id)
