# Совместимость и улучшения под Hermes Agent v1.0.0 (Olympus) — Micro-Spec

Источник: [Hermes Agent v1.0.0 — The Olympus Release](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.0) (`2e0157dd930767521e3f9ed1a7f61a7b59a0576d`, 2026-12-08)
База: плагин `590082f091e3fdefdefa9237131fdd6c605a004e`; живая работа плагина на Hermes v1.0.0 подтверждена на `srv-test` (2026-12-10)
Цель / в области работ: перевести CI `CURRENT_CORE_SHA` на Hermes v1.0.0, исправить Linux-регрессию `chmod` в `test_table_cdp.py`, внедрить ключевые возможности плагинной платформы v1.0.0 (`config_schema` для `hermes plugins config`, команду `/mute`, `ctx.register_rpc("status", ...)` для статуса в Desktop) и подтвердить чистоту hot-reload `connect -> disconnect -> connect` без поломки минимального Core 0.21.4.
Вне области работ / инварианты: без патчей Core; без нарушения совместимости с минимальным Core 0.21.4 (`>=0.21.4`) и baseline Core; RPC-метод статуса строго read-only и никогда не раскрывает токены, секреты или PII пользователей.
Допущения / зависимости: `ctx.register_rpc` доступен в Hermes v1.0.0+ и отсутствует в Core 0.21.4, поэтому регистрация проверяется через `hasattr(ctx, "register_rpc")`. Интерфейс Desktop молча деградирует при отсутствии `plugin.max-platform.status`.

| ID | Триггер / контекст | Требуемый результат | Приёмка / якоря в коде | Реализация | Проверка |
|---|---|---|---|---|---|
| OLY-001 | CI запускает `test-current-core` против Hermes v1.0.0 | `CURRENT_CORE_SHA` закреплён на `2e0157dd930767521e3f9ed1a7f61a7b59a0576d` (v1.0.0); `test_minimum_core_uses_legacy_browser_override` выставляет права исполнения на Linux; `docs/external-claims_RU.md` фиксирует совместимость с v1.0.0 | `.github/workflows/ci.yml`, `tests/test_table_cdp.py`, `tests/test_ci_pinned_core.py`, `docs/external-claims_RU.md` | Реализовано | Проверено 2026-12-10 |
| OLY-002 | Пользователь запускает `hermes plugins config max-platform` или `hermes plugins validate` | `plugin.yaml` объявляет валидную `config_schema` (`bool`/`str`/`int`/`float`), соответствующую ключам адаптера; валидация схемы проходит | `plugin.yaml`, `tests/test_olympus_compat.py` | Реализовано | Проверено 2026-12-10 |
| OLY-003 | Пользователь MAX вызывает `/mute` или gateway делает hot-reload канала MAX | `/mute` зарегистрирована в `MAX_BOT_COMMANDS` (21/32); `disconnect()` чисто отменяет `_voice_after_text_tasks` и `_client_retire_tasks`, повторный `connect -> disconnect -> connect` ничего не теряет | `adapter.py`, `README.md`, `README_RU.md`, `tests/test_olympus_compat.py` | Реализовано | Проверено 2026-12-10 |
| OLY-004 | Desktop-плагин запрашивает статус на Hermes v1.0.0+ (или на старом Core без RPC) | Python-плагин регистрирует `ctx.register_rpc("status", ...)` при наличии метода, возвращая безопасные метаданные (`platform`, `version`, `transport`, `table_as_image`, `table_layout`, `voice_after_text`); `desktop/plugin.js` показывает опциональный бейдж статуса и деградирует без ошибок при отсутствии RPC | `__init__.py`, `adapter.py`, `desktop/plugin.js`, `tests/desktop_locale_harness.cjs`, `tests/test_olympus_compat.py` | Реализовано | Проверено 2026-12-10 |
| OLY-005 | Последующие задачи после v1.0.0 зафиксированы в бэклоге | Визуальная проверка редизайна Desktop v1.0.0, интеграция `ctx.post_card`, перевод оставшихся `[PRIVATE]`-импортов на `plugin_api.json` и обновление SHA в каталоге явно внесены в бэклог | `BACKLOG.md`, `BACKLOG_RU.md` | Реализовано | Проверено 2026-12-10 |
| OLY-006 | Пользователь устанавливает плагин или запускает `hermes gateway setup` без встроенного Chromium | `after-install*.md` и `plugin.yaml` рекомендуют `hermes pm install chromium`; `interactive_setup()` по умолчанию включает PNG-таблицы и предлагает загрузку отсутствующего Chromium (`True`), запускает `hermes pm install chromium` при согласии и мягко переходит на Pillow-fallback при отказе или ошибке | `after-install.md`, `after-install_RU.md`, `plugin.yaml`, `adapter.py`, `tests/test_olympus_compat.py` | Реализовано | Проверено 2026-12-10 |

## Доказательства и передача

- Живое подтверждение (2026-12-10): пользователь подтвердил работу `max-platform` на Hermes Agent v1.0.0 на сервере `srv-test`.
- Статический аудит импортов против `NousResearch/hermes-agent@v1.0.0` (`hermes_cli/data/plugin_api.json`): 36 публичных импортов, 19 предупреждений о приватных импортах; модуль `tools/tts_text_normalize.py` удалён в v1.0.0 и уже закрыт fallback'ом в `adapter.py`.
- Автоматические цели проверки: `pytest tests/test_olympus_compat.py tests/test_table_cdp.py tests/test_ci_pinned_core.py`, `node tests/desktop_locale_harness.cjs`, `ruff check` и все четыре скрипта проверки документации.

## Постадаптационный аудит (2026-12-11)

- **Оценка `ctx.post_card`:** в `hermes_cli/plugins_context.py` на Hermes `v1.0.0` (`2e0157dd93`) метод `ctx.post_card` отсутствует; read-only диагностика в Desktop обслуживается через `ctx.register_rpc("status", _plugin_status_rpc)` (`OLY-005`, `DSP-001–003`).
- **Аудит `[PRIVATE]`-импортов Core:** `agent.redact` в плагине не используется; `StandaloneSendPolicy` и `tools.tts_text_normalize._strip_markdown_for_tts` защищены `try/except ImportError`-фоллбэками для Core `0.21.4`..`v1.0.0`; `hermes_cli.setup` импортируется лениво внутри `interactive_setup()`. Незащищённых приватных импортов на runtime-пути нет.
