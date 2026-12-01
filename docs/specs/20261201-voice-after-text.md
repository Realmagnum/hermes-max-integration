# Voice reply after text — Micro-Spec

Source: production evidence 2026-12-01 (Core auto-TTS speaks the whole reply before the text: a
2226-char reply held the text for 183 s; a platform restart inside that window dropped the text
while the voice still went out — "voice without text"). Baseline: `6074e551fb56faad4b87d7c144c408027a8d070a`.
Invariant: with the flag off, behaviour is byte-for-byte upstream (Core voices before the text);
with the flag on, the text is never delayed by, nor fails because of, voice synthesis.

| ID | Trigger | Required result | Acceptance | Implementation | Verification |
|---|---|---|---|---|---|
| MS-VOICE-TEXT-001 | Flag on, Core asks `_should_auto_tts_for_chat` | Answer False — otherwise Core still blocks the text on its own TTS | `tests/test_voice_after_text.py::test_flag_makes_core_skip_its_own_voice_but_adapter_still_voices` | `MaxAdapter._should_auto_tts_for_chat` | 16 passed |
| MS-VOICE-TEXT-002 | Flag off (default) | Probe unchanged (Core's order) | `test_flag_off_keeps_core_probe` | same | 16 passed |
| MS-VOICE-TEXT-003 | Flag on, reply `send` succeeds with a reply anchor | `send` returns without awaiting any TTS; one background task strips markdown, synthesizes, `send_voice(reply_to=anchor)`, removes the temp file | `test_text_is_sent_first_and_voice_follows` | `send` → `_schedule_voice_after_text` → `_synthesize_and_send_voice` | 16 passed |
| MS-VOICE-TEXT-004 | Flag on, chat has `/voice off` | Text only, no TTS call | `test_voice_off_for_chat_sends_text_only` | `_voice_after_text_for_chat` (super probe) | 16 passed |
| MS-VOICE-TEXT-005 | Footer / ledger redelivery (`send` without anchor) | Never spoken | `test_footer_and_redelivery_get_no_voice` | `reply_to` guard in `_schedule_voice_after_text` | 16 passed |
| MS-VOICE-TEXT-006 | Mode `voice_only` | Spoken only when the last inbound in that chat was voice | `test_voice_only_scope_follows_inbound_voice` | `_note_inbound_voice` / `_last_inbound_was_voice` (TTL `MAX_VOICE_INBOUND_TTL`) | 16 passed |
| MS-VOICE-TEXT-007 | TTS tool returns `success: false` | Text already delivered stays; one WARNING with the tool's error; no upload | `test_tts_failure_never_touches_the_text` | `except Exception` → `logger.warning` | 16 passed |
| MS-VOICE-TEXT-008 | `send` runs after the turn cleared `HERMES_SESSION_*` | The voice task binds platform+chat for its own context only; caller context untouched | `test_voice_uploads_after_core_cleared_the_session_context` | `set_session_vars` / `clear_session_vars` (task-local) | 16 passed |
| MS-VOICE-TEXT-009 | `disconnect()` while a voice is synthesizing | Task cancelled and awaited before transport shutdown; no upload | `test_disconnect_cancels_a_pending_voice` | `_cancel_voice_after_text` in `disconnect` | 16 passed |
| MS-VOICE-TEXT-010 | `send` runs inside the turn (session vars still bound — the production order) | Task inherits that identity; binds and clears nothing | `test_bound_turn_context_is_inherited_not_rebound` | context copy at `create_task` | 16 passed |
| MS-VOICE-TEXT-011 | TTS returns several separately valid files (`file_paths`) | Each file is sent as its own voice message; all removed | `test_chunked_tts_files_are_all_sent_and_removed` | loop over `paths` in `_synthesize_and_send_voice` | 16 passed |
| MS-VOICE-TEXT-012 | Internal caller passes `voice_after_text=False` (open clarify question from `send_buttons`) | Not spoken; `None` = decide by the usual rules (Core never passes it) | `test_internal_callers_can_opt_out` | keyword-only `send(..., voice_after_text=None)` → `allowed` | 16 passed |
| MS-VOICE-TEXT-013 | Voice fails, `MAX_VOICE_FAILURE_NOTICE` off (default) | No chat message — same silence as Core | `test_failure_notice_is_off_by_default_like_core` | `_voice_failure` returns before `send` | 16 passed |
| MS-VOICE-TEXT-014 | Voice fails, flag on | Exactly one notice per voice (also when several uploads fail), reply-anchored, plain words, distinct for a failed synthesis and a failed upload (also when a stage raises) — the technical reason stays in the log | `test_failure_notice_opt_in_tells_the_chat_once`, `test_failure_notice_keeps_the_error_out_of_the_chat`, `test_failure_notice_distinguishes_tts_from_upload` | `_voice_failure` → `send(..., voice_after_text=False)` | 16 passed |
| MS-VOICE-TEXT-015 | The notice itself is rejected by the API | Logged, never raised, never voiced | `test_failure_notice_is_never_voiced_and_never_raises` | try/except inside `_voice_failure` | 16 passed |

No Core patch: the adapter only overrides the documented probe and reuses Core's public helpers
(`build_auto_tts_output_path`, `tools.tts_tool.text_to_speech_tool`,
`tools.tts_text_normalize._strip_markdown_for_tts`, `gateway.session_context`). Per-chat voice
routing (`chat-voice-routing`) keeps working through the re-bound session identity.
