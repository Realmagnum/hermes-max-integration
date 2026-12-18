"""Voice reply AFTER the text (``MAX_VOICE_AFTER_TEXT``).

Production evidence (2026-12-01): the gateway's auto voice reply synthesizes the
whole reply BEFORE the text goes out — a 2226-char reply waited 183 s on TTS —
and when the platform restarted inside that window the text was dropped while
the voice still arrived ("voice without text").

With the flag on the adapter answers Core's ``_should_auto_tts_for_chat`` probe
with False (Core sends the text at once) and voices the reply itself once the
text is delivered. The on/off decision per chat stays Core's (``/voice`` sets,
``voice.auto_tts``, ``voice_only`` scope) — only the order changes.
"""

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
from gateway.platforms.base import SendResult

REPLY = "**Итог:** проверка прошла, `код` чистый." * 20  # long enough to be a real reply
ANCHOR = "m.inbound"


def _voice_on(a):
    """What ``voice.auto_tts: true`` + no /voice command leave on the adapter."""
    a._auto_tts_default = True
    a._auto_tts_mode = "all"
    a._auto_tts_enabled_chats = set()
    a._auto_tts_disabled_chats = set()


def _tts_ok(monkeypatch, calls, *, identity=None):
    """Record the TTS call and drop a real file where the tool promised one."""
    def fake_tts(text, output_path=None, **kwargs):
        calls.append({"text": text, "path": output_path, "identity": identity() if identity else None})
        Path(output_path).write_bytes(b"ID3fake")
        return json.dumps({"success": True, "file_path": output_path})
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", fake_tts)


async def _settle(a):
    """Let the background voice task run to completion (tests only)."""
    await asyncio.gather(*list(a._voice_after_text_tasks))


async def test_flag_makes_core_skip_its_own_voice_but_adapter_still_voices(make_adapter):
    """Core's probe must read False, or the text still waits for Core's TTS."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    assert a._should_auto_tts_for_chat("chat:-100") is False
    assert a._voice_after_text_for_chat("chat:-100") is True


async def test_flag_off_keeps_core_probe(make_adapter, monkeypatch):
    """Default behaviour is upstream's: Core voices before the text."""
    monkeypatch.delenv("MAX_VOICE_AFTER_TEXT", raising=False)
    a = make_adapter()
    _voice_on(a)
    assert a._voice_after_text is False
    assert a._should_auto_tts_for_chat("chat:-100") is True


async def test_text_is_sent_first_and_voice_follows(make_adapter, monkeypatch):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    result = await a.send("chat:-100", REPLY, reply_to=ANCHOR)

    assert result.success
    # The text send returned without awaiting any synthesis or upload.
    assert a._upload_send.await_count == 0
    assert calls == []

    await _settle(a)

    assert len(calls) == 1
    assert calls[0]["text"] == "Итог: проверка прошла, код чистый." * 20  # markdown stripped
    a._upload_send.assert_awaited_once()
    args = a._upload_send.await_args.args
    assert args[0] == "chat:-100" and args[2] == "audio" and args[4] == ANCHOR
    assert not os.path.exists(calls[0]["path"])  # temp audio removed after delivery


async def test_voice_off_for_chat_sends_text_only(make_adapter, monkeypatch):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_disabled_chats = {"chat:-100"}  # the user ran /voice off here
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert calls == []
    a._upload_send.assert_not_awaited()


async def test_footer_and_redelivery_get_no_voice(make_adapter, monkeypatch):
    """Footers and ledger redeliveries arrive through ``send`` without a reply
    anchor; they are not "the reply" and must not be spoken."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", "⚠️ footer line", metadata={"thread_id": None})).success
    assert (await a.send("chat:-100", REPLY)).success  # redelivery: no anchor
    await _settle(a)

    assert calls == []
    a._upload_send.assert_not_awaited()


async def test_voice_only_scope_follows_inbound_voice(make_adapter, monkeypatch):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "voice_only"
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    # Typed input: text only.
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []

    # Voice input in this chat: now the reply is spoken too.
    a._note_inbound_voice("chat:-100")
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert len(calls) == 1
    a._upload_send.assert_awaited_once()


async def test_tts_failure_never_touches_the_text(make_adapter, monkeypatch, caplog):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))

    def fake_tts(text, output_path=None, **kwargs):
        return json.dumps({"success": False, "error": "HTTP Error 429: Too Many Requests"})
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", fake_tts)

    with caplog.at_level("WARNING"):
        assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
        await _settle(a)

    a._upload_send.assert_not_awaited()
    assert "voice after text" in caplog.text and "429" in caplog.text


def _failing_tts(text, output_path=None, **kwargs):
    return json.dumps({"success": False, "error": "HTTP Error 429: Too Many Requests"})


async def test_failure_notice_is_off_by_default_like_core(make_adapter, monkeypatch, max_api):
    """Core stays silent in the chat when its voice fails; so does the default."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", _failing_tts)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert len(max_api.calls("POST", "/messages")) == 1  # the reply only — no notice


async def test_failure_notice_opt_in_tells_the_chat_once(make_adapter, monkeypatch, max_api):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._voice_failure_notice = True
    a._upload_send = AsyncMock(return_value=SendResult(success=False, error="HTTP 413"))
    made: list[str] = []

    def tts_two_files(text, output_path=None, **kwargs):
        first = Path(str(output_path))
        second = first.with_name(first.stem + ".chunk002" + first.suffix)
        for p in (first, second):
            p.write_bytes(b"ID3fake")
            made.append(str(p))
        return json.dumps({"success": True, "file_path": made[0], "file_paths": made})

    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", tts_two_files)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    posts = max_api.calls("POST", "/messages")
    assert len(posts) == 2  # reply + ONE notice although two uploads failed
    notice = max_api.json_body(posts[1])
    assert notice["text"] == "⚠️ Не получилось отправить сгенерированный голосовой ответ."  # audio exists, sending failed
    assert notice["link"] == {"type": "REPLY", "mid": ANCHOR}
    assert not any(os.path.exists(p) for p in made)


async def test_failure_notice_keeps_the_error_out_of_the_chat(make_adapter, monkeypatch, max_api, caplog):
    """Plain words for the chat; the technical reason goes to the log only."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._voice_failure_notice = True
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", _failing_tts)

    with caplog.at_level("WARNING"):
        assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
        await _settle(a)

    posts = max_api.calls("POST", "/messages")
    assert len(posts) == 2
    assert max_api.json_body(posts[1])["text"] == "⚠️ Не получилось сгенерировать голосовой ответ."
    assert "429" in caplog.text  # the reason is in the log
    a._upload_send.assert_not_awaited()


async def test_failure_notice_is_never_voiced_and_never_raises(make_adapter, monkeypatch, max_api, caplog):
    """The notice itself must not start a voice, and an undeliverable notice must not raise."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._voice_failure_notice = True
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", _failing_tts)
    ok_handler = max_api.handler

    def reject_notices(request: httpx.Request) -> httpx.Response:
        response = ok_handler(request)  # records the call
        if "⚠️" in request.content.decode("utf-8", "replace"):  # only a notice carries the warning sign
            return httpx.Response(400, json={"message": "bad request"}, request=request)
        return response

    monkeypatch.setattr(max_api, "handler", reject_notices)

    with caplog.at_level("WARNING"):
        # The reply goes out; the notice is rejected by the API — nothing may raise out of the task.
        assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
        await _settle(a)

    assert len(max_api.calls("POST", "/messages")) == 2
    assert a._upload_send.await_count == 0
    assert "voice failure notice not delivered" in caplog.text


async def test_bound_turn_context_is_inherited_not_rebound(make_adapter, monkeypatch):
    """In production ``send`` runs inside the turn (session vars still bound, cleared only in the
    caller's ``finally``): the task inherits that identity and must not bind or clear anything."""
    from gateway.session_context import (
        clear_session_vars,
        get_session_env,
        set_session_vars,
    )

    for name in ("HERMES_SESSION_PROFILE", "HERMES_SESSION_PLATFORM", "HERMES_SESSION_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    tokens = set_session_vars(platform="max", chat_id="chat:-100", profile="default")
    try:
        a = make_adapter(extra={"voice_after_text": True})
        _voice_on(a)
        a._upload_send = AsyncMock(return_value=SendResult(success=True))
        calls: list[dict] = []
        _tts_ok(monkeypatch, calls, identity=lambda: (
            get_session_env("HERMES_SESSION_PROFILE"), get_session_env("HERMES_SESSION_PLATFORM"),
            get_session_env("HERMES_SESSION_CHAT_ID")))

        assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
        await _settle(a)

        assert calls[0]["identity"] == ("default", "max", "chat:-100")
        # Still bound after the voice task finished: the task did not clear the caller's context.
        assert get_session_env("HERMES_SESSION_CHAT_ID") == "chat:-100"
    finally:
        clear_session_vars(tokens)


async def test_chunked_tts_files_are_all_sent_and_removed(make_adapter, monkeypatch):
    """Long replies come back as several separately valid files; each is sent, all are removed."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    made: list[str] = []

    def chunked_tts(text, output_path=None, **kwargs):
        first = Path(str(output_path))
        second = first.with_name(first.stem + ".chunk002" + first.suffix)
        for p in (first, second):
            p.write_bytes(b"ID3fake")
            made.append(str(p))
        return json.dumps({"success": True, "file_path": str(first), "file_paths": made})

    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", chunked_tts)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert a._upload_send.await_count == 2
    assert [c.args[1] for c in a._upload_send.await_args_list] == made
    assert not any(os.path.exists(p) for p in made)


async def test_internal_callers_can_opt_out(make_adapter, monkeypatch):
    """``send_buttons``' open-ended clarify question reuses ``send`` with a reply anchor; it is
    a prompt, not the reply, and must not be spoken."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", "Уточните дату?", reply_to=ANCHOR, voice_after_text=False)).success
    await _settle(a)
    assert calls == []

    # ``None`` means "decide by the usual rules" (Core never passes the flag).
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR, voice_after_text=None)).success
    await _settle(a)
    assert len(calls) == 1


async def test_voice_uploads_after_core_cleared_the_session_context(make_adapter, monkeypatch):
    """``send`` runs after the turn cleared its session vars; the per-chat voice
    route (chat-voice-routing) reads them, so the task must re-bind the chat."""
    from gateway.session_context import get_session_env

    # The env bridge falls back to os.environ when no ContextVar is bound; a test run from
    # inside a live turn inherits HERMES_SESSION_* — remove them so "nothing bound" holds.
    for name in ("HERMES_SESSION_PROFILE", "HERMES_SESSION_PLATFORM", "HERMES_SESSION_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls, identity=lambda: (
        get_session_env("HERMES_SESSION_PLATFORM"), get_session_env("HERMES_SESSION_CHAT_ID")))
    assert get_session_env("HERMES_SESSION_CHAT_ID") == ""  # precondition: nothing bound here

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert calls[0]["identity"] == ("max", "chat:-100")
    # The binding was task-local: this context is untouched.
    assert get_session_env("HERMES_SESSION_CHAT_ID") == ""
    a._upload_send.assert_awaited_once()


async def test_disconnect_cancels_a_pending_voice(make_adapter, monkeypatch):
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    release = threading.Event()

    def slow_tts(text, output_path=None, **kwargs):
        release.wait(10)
        return json.dumps({"success": False, "error": "released"})
    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", slow_tts)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    assert len(a._voice_after_text_tasks) == 1
    try:
        await a.disconnect()
        assert a._voice_after_text_tasks == set()
    finally:
        release.set()
    a._upload_send.assert_not_awaited()


async def test_failure_notice_distinguishes_tts_from_upload(make_adapter, monkeypatch, max_api, tmp_path):
    """Plain words, but the user learns whether nothing was synthesised or the audio could not be sent."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._voice_failure_notice = True

    def tts_raises(text, output_path=None, **kwargs):
        raise RuntimeError("converter down")

    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", tts_raises)
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["text"] == "⚠️ Не получилось сгенерировать голосовой ответ."

    audio = tmp_path / "reply.mp3"
    audio.write_bytes(b"ID3fake")

    def tts_ok(text, output_path=None, **kwargs):
        return json.dumps({"success": True, "file_path": str(audio)})

    monkeypatch.setattr("tools.tts_tool.text_to_speech_tool", tts_ok)
    a._upload_send = AsyncMock(side_effect=RuntimeError("upload exploded"))
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert max_api.json_body(max_api.calls("POST", "/messages")[-1])["text"] == "⚠️ Не получилось отправить сгенерированный голосовой ответ."


def _patch_current_scope(monkeypatch, fn) -> None:
    try:
        import hermes_scope
    except ImportError:
        import sys
        import types

        monkeypatch.setitem(sys.modules, "hermes_scope", types.SimpleNamespace(current_scope=fn))
    else:
        monkeypatch.setattr(hermes_scope, "current_scope", fn)


async def test_vat_001_synthesis_runs_under_captured_profile_home(make_adapter, monkeypatch, tmp_path):
    """Outside the turn the tts tool resolves the process-default config; the task
    must re-bind the profile home captured while Core's probe was in scope."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    home = str(tmp_path / "profile-alex")
    (tmp_path / "profile-alex").mkdir()

    class _Scope:
        def home(self):
            return home
    _patch_current_scope(monkeypatch, lambda: _Scope())
    assert a._should_auto_tts_for_chat("chat:-100") is False  # Core's probe captures
    _patch_current_scope(monkeypatch, lambda: None)  # the turn is over

    from hermes_constants import get_hermes_home_override

    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls, identity=get_hermes_home_override)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert len(calls) == 1
    assert calls[0]["identity"] == home  # the tool saw the chat's profile home


async def test_vat_001_without_capture_keeps_process_config(make_adapter, monkeypatch):
    """No probe happened (flag off earlier, restart, redelivery): behavior is unchanged."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    _patch_current_scope(monkeypatch, lambda: None)

    from hermes_constants import get_hermes_home_override

    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls, identity=get_hermes_home_override)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)

    assert len(calls) == 1
    assert calls[0]["identity"] is None


async def test_vat_001_nonexistent_home_is_never_bound(make_adapter, monkeypatch, tmp_path):
    """A scope value that is not an existing directory must not poison the override."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)

    class _Scope:
        def home(self):
            return str(tmp_path / "ghost")

    _patch_current_scope(monkeypatch, lambda: _Scope())
    a._should_auto_tts_for_chat("chat:-100")
    assert a._chat_voice_homes == {}


async def test_vat_002_per_chat_off_silences_even_with_default_on(make_adapter, monkeypatch):
    """The runner's off row is authoritative even when the adapter's sets missed it
    (a missed sync): the default alone must not voice an off chat."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_enabled_chats.add("chat:-100")  # stale enable
    _bind_runner(a, {"max:chat:-100": "off"})
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []
    a._note_inbound_voice("chat:-100")
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []


class _Runner:
    """Duck-type of the GatewayRunner pieces the voice decision reads (``_voice_mode``)."""

    def __init__(self, modes: dict[str, str]):
        self._voice_mode = modes

    def _handle_message(self, event):  # bound below; only __self__ matters
        pass


def _bind_runner(a, modes: dict[str, str]) -> None:
    a._message_handler = _Runner(modes)._handle_message


async def test_vat_002_per_chat_voice_only_beats_global_all(make_adapter, monkeypatch):
    """A chat turned voice_only by /voice must stay text on typed input even when the owner
    profile's global ``voice.auto_tts_mode`` is ``all`` — the per-chat mode is the runner's."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "all"
    _bind_runner(a, {"max:chat:-100": "voice_only"})
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []

    a._note_inbound_voice("chat:-100")  # this turn's own input is a voice note
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert len(calls) == 1


async def test_vat_002_typed_input_closes_the_voice_scope(make_adapter, monkeypatch):
    """Core voices the reply of the turn whose input was voice: after a typed input in the
    same chat the sticky note must not voice the next reply inside the TTL."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "voice_only"
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    a._note_inbound_voice("chat:-100")
    a._clear_inbound_voice("chat:-100")  # what the ingress does for a text message
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []


async def test_vat_003_per_chat_all_leaves_voice_to_core(make_adapter, monkeypatch):
    """Mode ``all`` is spoken by Core itself ahead of the text; a second synthesis after
    the text would deliver the same reply twice, so the adapter stays out of it."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "voice_only"
    _bind_runner(a, {"max:chat:-100": "all"})
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []


async def test_vat_003_command_answer_stays_text_in_every_mode(make_adapter, monkeypatch):
    """The reply lane also carries /voice and /help confirmations; while a slash command
    was the chat's last input nothing gets voiced, and the flag neither survives its
    window nor a following normal message."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "all"
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    a._inbound_command_at["chat:-100"] = time.monotonic()
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert calls == []

    a._inbound_command_at["chat:-100"] = time.monotonic() - 121
    assert (await a.send("chat:-100", REPLY, reply_to=ANCHOR)).success
    await _settle(a)
    assert len(calls) == 1


async def test_vat_003_voice_scope_voices_unanchored_send_once(make_adapter, monkeypatch):
    """The spoken answer to a voice note must not depend on the reply anchor (the lane
    often delivers without one), and the scope is consumed by that first voice so the
    trailing footer stays text."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "voice_only"
    _bind_runner(a, {"max:chat:-100": "voice_only"})
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    a._note_inbound_voice("chat:-100", "m.voice-note")
    assert (await a.send("chat:-100", REPLY)).success
    await _settle(a)
    assert len(calls) == 1
    assert (await a.send("chat:-100", "footer line")).success
    await _settle(a)
    assert len(calls) == 1


async def test_vat_003_all_mode_voice_note_turn_gets_voice(make_adapter, monkeypatch):
    """Core voices `all` text replies itself and skips voice-note turns, assuming the base
    engine voice-after-text disables — the adapter must speak exactly those turns."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    _bind_runner(a, {"max:chat:-100": "all"})
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    a._note_inbound_voice("chat:-100", "m.voice-note")
    assert (await a.send("chat:-100", REPLY)).success
    await _settle(a)
    assert len(calls) == 1


async def test_vat_004_transcript_echo_is_never_voiced_and_keeps_the_scope(make_adapter, monkeypatch):
    """The 🎙️ transcript echo rides the reply lane right after a voice note; it must not be
    spoken and must not consume the scope the reply's voice depends on."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._auto_tts_mode = "voice_only"
    a._upload_send = AsyncMock(return_value=SendResult(success=True))
    calls: list[dict] = []
    _tts_ok(monkeypatch, calls)

    a._note_inbound_voice("chat:-100", "m.voice-note")
    assert (await a.send("chat:-100", '🎙️ "Проверка ответа на аудио."')).success
    await _settle(a)
    assert calls == []

    assert (await a.send("chat:-100", REPLY)).success
    await _settle(a)
    assert len(calls) == 1


async def test_vat_002_mode_key_respects_owner_profile_namespace(make_adapter, monkeypatch):
    """A profiled adapter reads only the profiled row; the other bot's row in the same chat
    must not decide its voice."""
    a = make_adapter(extra={"voice_after_text": True})
    _voice_on(a)
    a._owner_profile = "alex"
    a._auto_tts_mode = "all"
    _bind_runner(a, {"max:chat:-100": "voice_only"})  # the default bot's row
    assert a._chat_voice_mode("chat:-100") is None
    _bind_runner(a, {"alex:max:chat:-100": "voice_only"})
    assert a._chat_voice_mode("chat:-100") == "voice_only"
