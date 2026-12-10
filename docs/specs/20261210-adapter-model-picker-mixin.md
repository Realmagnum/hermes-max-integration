# Micro-Spec: Extract Model Picker into `mixins/models.py` (MOD-001–003)

[Russian version](20261210-adapter-model-picker-mixin_RU.md)

Status: **Implemented** (2026-12-10).

## Goal

Start decomposing the monolithic `adapter.py` (~4500 lines) by extracting the interactive `/model` picker flow (`_handle_model_callback`, `send_model_picker`, `_on_model_provider_selected`, `_on_model_page_selected`, `_on_model_picked`, `_on_model_back`, `_on_model_cancel`) into a dedicated `ModelPickerMixin` in `mixins/models.py` with zero behavior change.

## Requirements

- **MOD-001 — `mixins/models.py` (`ModelPickerMixin`):** Encapsulates all interactive model-picker rendering, pagination, in-place edit/fallback (`PCK-001–003`), back/cancel/pick handlers, and `MODEL_PICKER_TTL_SECONDS`.
- **MOD-002 — Public compatibility preserved:** `adapter.py` re-exports `MODEL_PICKER_TTL_SECONDS` and mixes `ModelPickerMixin` into `MaxAdapter`, preserving every method name, signature, owner binding, TTL check, and state structure.
- **MOD-003 — Zero regression:** Full `tests/test_model_picker.py` suite passes unchanged, and `ruff check` + doc checks pass with zero errors.
