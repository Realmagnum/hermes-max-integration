# Микроспецификация: защита под MAX API 2026 — мягкие ошибки, forward-сообщения, обрезка имён файлов и превью ссылок (A26-001–004)

[Английская версия](20261213-max-api-2026-hardening.md)

Статус: **Реализовано** (2026-12-13).

## Цель

Усилить транспорт MAX под особенности MAX Bot API 2026: обрабатывать `HTTP 200` с `success: false` как ошибку, разворачивать пересланные (`forward`) сообщения в контекст агента, обрезать имена файлов до 200 символов с сохранением расширения и поддержать опцию `MAX_DISABLE_LINK_PREVIEW`.

## Требования

- **A26-001 — Детектирование `HTTP 200` + `success: false`:** `check_max_json_response(data)` в `mixins/base.py` выбрасывает `MaxApiResponseError(code, message)` при `data.get("success") is False`. Подключено в исходящих отправках (`send`, `send_image`, `send_multiple_images`, `_post_interactive`, `_edit_interactive`, `delete_message`, `send_ready_attachment`) и `_poll_loop`.
- **A26-002 — Разворачивание пересланных сообщений:** Если во входящем `message_created` присутствует `message.link` с `type == "forward"` (без учёта регистра), адаптер извлекает автора и текст пересланного сообщения и добавляет префикс `[Forwarded from <author>]:\n<text>` (или `[Forwarded]:\n<text>`) перед текстом пользователя.
- **A26-003 — Обрезка имени файла до 200 символов с сохранением расширения:** `truncate_filename(name, max_len=200)` аккуратно усекает длинные имена файлов, сохраняя расширение. Применяется в multipart-загрузке (`mixins/upload_stream.py`) и сохранении входящих документов (`adapter.py`).
- **A26-004 — `MAX_DISABLE_LINK_PREVIEW` (по умолчанию `false`):** Настраивается через env `MAX_DISABLE_LINK_PREVIEW`, YAML `platforms.max.disable_link_preview` и `plugin.yaml` `config_schema`. При включении добавляет query-параметр `disable_link_preview=true` в `POST /messages`.

## Проверка

- `tests/test_api_2026_hardening.py` покрывает все 4 контракта (`A26-001`–`A26-004`).
