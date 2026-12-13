# Микроспецификация: персистентный marker polling и тихие часы (SQH-001–003)

[Английская версия](20261213-polling-marker-and-quiet-hours.md)

Статус: **Реализовано** (2026-12-13).

## Цель

Исключить потерю сообщений при перезапуске шлюза за счёт сохранения `marker` long polling на диск (at-least-once) и отключать ночные push-уведомления (`notify: false`) в заданные тихие часы (`MAX_QUIET_HOURS`).

## Требования

- **SQH-001 — Персистентный `marker` long polling (at-least-once):** `_poll_loop` загружает последний сохранённый `marker` из `<HERMES_HOME>/max_poll_state.json` (права `0600` на POSIX, атомарная запись через `os.replace`), если файл не старше 24 часов, и сохраняет новый `marker` только *после* обработки всех апдейтов батча. Повреждённые/отсутствующие файлы безопасно откатываются к `0`.
- **SQH-002 — Тихие часы (`MAX_QUIET_HOURS`):** Принимает `HH:MM-HH:MM` (включая переход через полночь `23:00-08:00`, пусто = выкл.) через env `MAX_QUIET_HOURS`, YAML `platforms.max.quiet_hours` и `plugin.yaml` `config_schema`. В тихие часы исходящие `send()` и standalone/cron сообщения выставляют `"notify": false` в `POST /messages`.
- **SQH-003 — Регрессионные тесты:** `tests/test_polling_marker_and_quiet_hours.py` покрывает сохранение/восстановление `marker`, откат при битом/устаревшем файле, дневные и ночные окна тихих часов и `"notify": false` на проводе.
