# Микроспецификация: вынос Model Picker в `mixins/models.py` (MOD-001–003)

[Английская версия](20261210-adapter-model-picker-mixin.md)

Статус: **Реализовано** (2026-12-10).

## Цель

Начать декомпозицию монолитного `adapter.py` (~4500 строк), вынеся интерактивный `/model` picker (`_handle_model_callback`, `send_model_picker`, `_on_model_provider_selected`, `_on_model_page_selected`, `_on_model_picked`, `_on_model_back`, `_on_model_cancel`) в отдельный `ModelPickerMixin` в `mixins/models.py` без изменения поведения.

## Требования

- **MOD-001 — `mixins/models.py` (`ModelPickerMixin`):** Инкапсулирует рендеринг интерактивного выбора модели, пагинацию, редактирование на месте и fallback (`PCK-001–003`), обработчики back/cancel/pick и константу `MODEL_PICKER_TTL_SECONDS`.
- **MOD-002 — Сохранение совместимости:** `adapter.py` реэкспортирует `MODEL_PICKER_TTL_SECONDS` и наследует `ModelPickerMixin` в `MaxAdapter`, сохраняя все имена методов, сигнатуры, привязку владельца, проверки TTL и структуру состояния.
- **MOD-003 — Без регрессий:** Весь набор `tests/test_model_picker.py` проходит без изменений, `ruff check` и проверки документации проходят с 0 ошибок.
