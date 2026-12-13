# Микроспецификация: исходящий rate-limiter (per-chat и глобальный) с приоритетным каналом (RLIM-001–003)

[Английская версия](20261213-outbound-rate-limiter.md)

Статус: **Реализовано** (2026-12-13).

## Цель

Предотвратить `429 Too Many Requests` при одновременном стриминге, батчах изображений и cron-доставках за счёт ограничения исходящих запросов под лимит MAX (по умолчанию 2 req/s на чат, 30 req/s глобально), сохраняя приоритетный канал для `approvals` и `clarify`.

## Требования

- **RLIM-001 — `OutboundRateLimiter` (`mixins/rate_limit.py`):** Token-bucket лимитер с настраиваемыми `per_chat_rate` (по умолчанию `2.0` req/s, `MAX_RATE_PER_CHAT`) и `global_rate` (по умолчанию `30.0` req/s, `MAX_RATE_GLOBAL`). Ограничивает кэш чатов до 1024 записей с очисткой неактивных бакетов.
- **RLIM-002 — Приоритетный канал (`priority="critical"`):** Вызовы с `priority="critical"` обходят per-chat задержку и учитывают только глобальный потолок 30 req/s. Используется в `_send_exec_approval_prompt` и clarify-вопросах через `_post_interactive(..., priority="critical")`.
- **RLIM-003 — Интеграция и тесты:** Подключено в `MaxAdapter.send()` и `ButtonsMixin._post_interactive()`. `tests/test_outbound_rate_limiter.py` проверяет per-chat/global ограничения, обход per-chat для `critical` и очистку старых бакетов.
