# Микроспецификация: расширенная read-only диагностика RPC и Desktop (DSP-001–003)

[Английская версия](20261210-desktop-diagnostics-rpc.md)

Статус: **Реализовано** (2026-12-10).

## Цель

Отдавать безопасную read-only диагностику (активный рендерер таблиц `cdp` / `pillow` / `disabled`, доступность Chromium и флаг `sessions_resume_full_tail`) через RPC `status` в Hermes v1.0.0 и отображать компактный бейдж рендерера в Hermes Desktop (`desktop/plugin.js`).

## Требования

- **DSP-001 — Расширение `_plugin_status_rpc`:** `_plugin_status_rpc` в `adapter.py` добавляет три read-only поля без секретов, путей на диске и PII:
  - `sessions_resume_full_tail` (`bool`, по умолчанию `True`);
  - `chromium_available` (`bool`, вычисляется через read-only `mixins.table_cdp._resolve_browser()`, без запуска и без установки Chromium);
  - `table_renderer` (`"disabled"` при `table_as_image=False`, `"cdp"` при `table_as_image=True` и `chromium_available=True`, иначе `"pillow"`).
- **DSP-002 — Бейдж в шапке Desktop:** `desktop/plugin.js` показывает компактный read-only бейдж (`CDP` или `Pillow`) рядом с бейджем транспорта при включённом `pluginStatus.table_as_image`, с локализованными EN/RU подсказками и тихим fallback при отсутствии RPC `status`.
- **DSP-003 — Регрессионные тесты:** `tests/test_olympus_compat.py` проверяет все три состояния рендерера (`cdp`, `pillow`, `disabled`), дефолт/переопределение `sessions_resume_full_tail` и отсутствие утечки секретов и файловых путей в ответе RPC.
