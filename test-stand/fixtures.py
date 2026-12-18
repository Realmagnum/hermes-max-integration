"""Self-contained MAX Bot API payload builders and secret redaction for the test stand.

No pytest dependency so the stand can run inside any clean Python/Hermes environment.
"""
from __future__ import annotations

import copy
import time
from typing import Any

BOT_USER_ID = 12345
DIALOG_CHAT_ID = -100000000


def dm_message_created(
    text: str,
    *,
    mid: str = "mid.dm.1",
    user_id: int = 42,
    chat_id: int = DIALOG_CHAT_ID,
    user_name: str = "Stand User",
    attachments: list[dict[str, Any]] | None = None,
    link: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a realistic MAX ``message_created`` update for a direct dialog."""
    body: dict[str, Any] = {"mid": mid, "seq": 0, "text": text}
    if attachments:
        body["attachments"] = attachments
    message: dict[str, Any] = {
        "recipient": {
            "chat_id": chat_id,
            "chat_type": "dialog",
            "user_id": BOT_USER_ID,
        },
        "timestamp": int(time.time() * 1000),
        "body": body,
        "sender": {
            "user_id": user_id,
            "first_name": user_name,
            "name": user_name,
            "is_bot": False,
        },
    }
    if link is not None:
        message["link"] = link
    return {
        "timestamp": message["timestamp"],
        "message": message,
        "update_type": "message_created",
    }


def group_message_created(
    text: str,
    *,
    mid: str = "mid.grp.1",
    user_id: int = 42,
    chat_id: int = -777,
    chat_title: str = "Stand Group",
    user_name: str = "Stand User",
) -> dict[str, Any]:
    """Build a realistic MAX ``message_created`` update for a group chat."""
    ts = int(time.time() * 1000)
    return {
        "timestamp": ts,
        "chat": {"chat_id": chat_id, "title": chat_title, "type": "chat"},
        "message": {
            "recipient": {"chat_id": chat_id, "chat_type": "chat"},
            "timestamp": ts,
            "body": {"mid": mid, "seq": 0, "text": text},
            "sender": {
                "user_id": user_id,
                "first_name": user_name,
                "name": user_name,
                "is_bot": False,
            },
        },
        "update_type": "message_created",
    }


def message_callback(
    payload: str,
    *,
    user_id: int = 42,
    mid: str = "mid-sim-1",
    chat_id: int | None = None,
    callback_id: str = "cb-stand-1",
) -> dict[str, Any]:
    """Build a realistic MAX ``message_callback`` update."""
    ts = int(time.time() * 1000)
    recipient: dict[str, Any] = (
        {"chat_id": DIALOG_CHAT_ID, "chat_type": "dialog", "user_id": BOT_USER_ID}
        if chat_id is None
        else {"chat_id": chat_id, "chat_type": "chat"}
    )
    return {
        "timestamp": ts,
        "update_type": "message_callback",
        "callback": {
            "timestamp": ts,
            "callback_id": callback_id,
            "payload": payload,
            "user": {"user_id": user_id, "name": f"User {user_id}", "is_bot": False},
        },
        "message": {
            "recipient": recipient,
            "body": {"mid": mid},
        },
    }


def redact_secrets(value: Any, secrets: list[str] | tuple[str, ...] | set[str]) -> Any:
    """Recursively replace non-empty secret strings with ``<REDACTED>``."""
    active = [s for s in secrets if s]
    if not active:
        return copy.deepcopy(value)
    if isinstance(value, str):
        out = value
        for secret in active:
            if secret in out:
                out = out.replace(secret, "<REDACTED>")
        return out
    if isinstance(value, dict):
        return {k: redact_secrets(v, active) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(item, active) for item in value]
    return value
