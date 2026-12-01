# Голосовой ответ после текста — микро-спецификация

Источник: производственное наблюдение 01.12.2026 (автоозвучка Core проговаривает весь ответ до
отправки текста: ответ 2226 симв. держал текст 183 с; рестарт платформы внутри этого окна ронял
текст, голос же уходил позже — «голос без текста»). Базовая линия: `6074e551fb56faad4b87d7c144c408027a8d070a`.
Инвариант: с выключенным флагом поведение повторяет upstream (Core озвучивает до текста); с
включённым — текст никогда не задерживается и не падает из-за синтеза голоса.

| ID | Триггер | Обязательный результат | Приёмка | Реализация | Проверка |
|---|---|---|---|---|---|
| MS-VOICE-TEXT-001 | Флаг включён, Core спрашивает `_should_auto_tts_for_chat` | Ответ False — иначе Core по-прежнему держит текст на своём TTS | `tests/test_voice_after_text.py::test_flag_makes_core_skip_its_own_voice_but_adapter_still_voices` | `MaxAdapter._should_auto_tts_for_chat` | 16 passed |
| MS-VOICE-TEXT-002 | Флаг выключен (по умолчанию) | Проб не меняется (порядок Core) | `test_flag_off_keeps_core_probe` | там же | 16 passed |
| MS-VOICE-TEXT-003 | Флаг включён, `send` ответа с reply-якорем успешен | `send` возвращается, не ожидая TTS; одна фоновая задача снимает разметку, синтезирует, `send_voice(reply_to=anchor)`, удаляет временный файл | `test_text_is_sent_first_and_voice_follows` | `send` → `_schedule_voice_after_text` → `_synthesize_and_send_voice` | 16 passed |
| MS-VOICE-TEXT-004 | Флаг включён, в чате `/voice off` | Только текст, вызова TTS нет | `test_voice_off_for_chat_sends_text_only` | `_voice_after_text_for_chat` (проб родителя) | 16 passed |
| MS-VOICE-TEXT-005 | Сноска / повторная доставка из ledger (`send` без якоря) | Не озвучиваются никогда | `test_footer_and_redelivery_get_no_voice` | проверка `reply_to` в `_schedule_voice_after_text` | 16 passed |
| MS-VOICE-TEXT-006 | Режим `voice_only` | Озвучивается, только если последнее входящее в чате было голосовым | `test_voice_only_scope_follows_inbound_voice` | `_note_inbound_voice` / `_last_inbound_was_voice` (TTL `MAX_VOICE_INBOUND_TTL`) | 16 passed |
| MS-VOICE-TEXT-007 | TTS-инструмент вернул `success: false` | Уже доставленный текст остаётся; одно WARNING с ошибкой инструмента; загрузки нет | `test_tts_failure_never_touches_the_text` | `except Exception` → `logger.warning` | 16 passed |
| MS-VOICE-TEXT-008 | `send` идёт после того, как ход очистил `HERMES_SESSION_*` | Задача озвучки связывает platform+chat только в своём контексте; контекст вызывающего не тронут | `test_voice_uploads_after_core_cleared_the_session_context` | `set_session_vars` / `clear_session_vars` (task-local) | 16 passed |
| MS-VOICE-TEXT-009 | `disconnect()` во время синтеза | Задача отменена и дождана до закрытия транспорта; загрузки нет | `test_disconnect_cancels_a_pending_voice` | `_cancel_voice_after_text` в `disconnect` | 16 passed |
| MS-VOICE-TEXT-010 | `send` идёт внутри хода (переменные сессии ещё связаны — производственный порядок) | Задача наследует эту идентичность; ничего не связывает и не чистит | `test_bound_turn_context_is_inherited_not_rebound` | копия контекста при `create_task` | 16 passed |
| MS-VOICE-TEXT-011 | TTS вернул несколько самостоятельных файлов (`file_paths`) | Каждый файл уходит отдельным голосовым; все удаляются | `test_chunked_tts_files_are_all_sent_and_removed` | цикл по `paths` в `_synthesize_and_send_voice` | 16 passed |
| MS-VOICE-TEXT-012 | Внутренний вызывающий передал `voice_after_text=false` (открытый уточняющий вопрос из `send_buttons`) | Не озвучивается; `None` = решать по общим правилам (Core флаг не передаёт) | `test_internal_callers_can_opt_out` | keyword-only `send(..., voice_after_text=None)` → `allowed` | 16 passed |
| MS-VOICE-TEXT-013 | Голос не удался, `MAX_VOICE_FAILURE_NOTICE` выкл. (по умолчанию) | Сообщения в чат нет — то же молчание, что у Core | `test_failure_notice_is_off_by_default_like_core` | `_voice_failure` выходит до `send` | 16 passed |
| MS-VOICE-TEXT-014 | Голос не удался, флаг вкл. | Ровно одна записка на озвучку (и при нескольких неудачных загрузках), с reply-якорем, без технических деталей, разными фразами для сбоя синтеза и сбоя отправки (в т.ч. когда стадия бросает исключение) — причина остаётся в логе | `test_failure_notice_opt_in_tells_the_chat_once`, `test_failure_notice_keeps_the_error_out_of_the_chat`, `test_failure_notice_distinguishes_tts_from_upload` | `_voice_failure` → `send(..., voice_after_text=False)` | 16 passed |
| MS-VOICE-TEXT-015 | Саму записку отклонил API | Логируется, не бросает исключение, не озвучивается | `test_failure_notice_is_never_voiced_and_never_raises` | try/except внутри `_voice_failure` | 16 passed |

Без патча Core: адаптер переопределяет только документированный проб и переиспользует публичные
хелперы Core (`build_auto_tts_output_path`, `tools.tts_tool.text_to_speech_tool`,
`tools.tts_text_normalize._strip_markdown_for_tts`, `gateway.session_context`). Маршрутизация голоса
по чатам (`chat-voice-routing`) продолжает работать через заново связанную идентичность сессии.
