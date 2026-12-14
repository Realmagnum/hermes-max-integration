"""Persistent bounded LRU index mapping MAX message IDs to Hermes session IDs (RPLY-001)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class ReplySessionIndex:
    """Bounded on-disk LRU map ``mid -> {session_id, chat_id, ts}``."""

    def __init__(self, path: Path | None, *, max_entries: int = 500) -> None:
        self._path = path
        self._max_entries = max(1, int(max_entries))
        self._entries: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._dirty = False
        self._flush_handle: asyncio.TimerHandle | None = None
        self._load()

    def _load(self) -> None:
        if not self._path or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for mid, entry in raw.items():
                    if isinstance(mid, str) and isinstance(entry, dict) and entry.get("session_id"):
                        self._entries[mid] = {
                            "session_id": str(entry["session_id"]),
                            "chat_id": str(entry.get("chat_id") or ""),
                            "ts": float(entry.get("ts") or 0.0),
                        }
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
        except Exception:  # noqa: BLE001 — corrupt state must never block startup
            logger.debug("MAX: ignoring unreadable reply session index %s", self._path)

    def flush(self) -> None:
        """Persist dirty index entries to disk synchronously."""
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        if not self._dirty:
            return
        self._dirty = False
        self._save()

    def _schedule_flush(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.flush()
            return
        if self._flush_handle is not None:
            return

        def _kick() -> None:
            self._flush_handle = None
            if self._dirty:
                loop.run_in_executor(None, self.flush)

        self._flush_handle = loop.call_later(0.5, _kick)

    def _save(self) -> None:
        if not self._path:
            return
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self._path.with_name(f"{self._path.name}.tmp.{os.getpid()}")
            tmp.write_text(json.dumps(self._entries, ensure_ascii=False), encoding="utf-8")
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self._path)
        except Exception:  # noqa: BLE001 — persistence failure must not break messaging
            logger.debug("MAX: failed to persist reply session index to %s", self._path)

    def record(self, mid: str, session_id: str, chat_id: str = "") -> None:
        clean_mid = str(mid or "").strip()
        clean_sid = str(session_id or "").strip()
        if not clean_mid or not clean_sid:
            return
        if clean_mid in self._entries:
            self._entries.move_to_end(clean_mid)
        self._entries[clean_mid] = {
            "session_id": clean_sid,
            "chat_id": str(chat_id or ""),
            "ts": time.time(),
        }
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        self._dirty = True
        self._schedule_flush()

    def lookup(self, mid: str) -> dict[str, Any] | None:
        clean_mid = str(mid or "").strip()
        if not clean_mid:
            return None
        entry = self._entries.get(clean_mid)
        if entry is None:
            return None
        self._entries.move_to_end(clean_mid)
        return dict(entry)

    def __len__(self) -> int:
        return len(self._entries)
