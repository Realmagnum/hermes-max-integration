# Микроспецификация: редактирование picker на месте и безопасный fallback (PCK-001–004)

[Английская версия](20261210-picker-edit-pagination.md)

Статус: **Реализовано** (2026-12-10). Закрывает `PICKER-01`.

## Цель

Убрать мигание чата и потерю интерактивного picker при пагинации `/model`, переходах provider/back и обновлении `/sessions`: редактировать существующее сообщение на месте (`PUT /messages` с обновлённой `inline_keyboard`), а при ошибке переходить на send-before-delete, чтобы сбой отправки никогда не уничтожал рабочий picker.

## Требования

- **PCK-001 — Транспортный хелпер `_edit_interactive`:** `ButtonsMixin` предоставляет `_edit_interactive(chat_id, message_id, text, buttons)`, отправляющий `PUT {MAX_API_BASE}/messages?message_id=<id>` с `format: "markdown"` и `attachments: [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]`. Ошибки фиксируются через `_note_transport_failure` и возвращают `SendResult(success=False)` без исключения.
- **PCK-002 — Переходы model picker на месте:** `_on_model_provider_selected` (как выбор провайдера, так и перелистывание страниц) и `_on_model_back` сначала пробуют `_edit_interactive` для текущего активного сообщения. При успехе `message_id` сохраняется, `delete_message` и искусственная задержка `sleep(0.3)` не выполняются.
- **PCK-003 — Fallback send-before-delete и откат состояния:** Если `_edit_interactive` не удался (или нет `message_id`), адаптер сначала вызывает `_post_interactive`. Только при успехе `_post_interactive` обновляется сохранённый `message_id` и (best-effort) удаляется старое сообщение. Если не удались оба вызова, старое сообщение НЕ удаляется, а состояние (`selected_provider`, `model_page`, `model_total_pages`, ID сообщений) сохраняется, оставляя picker рабочим и привязанным к владельцу.
- **PCK-004 — Обновление `/sessions` на месте:** Нажатие `refresh` в `/sessions` пытается обновить существующее сообщение через `_edit_interactive` с новым `interaction_id`, привязанным к тому же `message_id`, владельцу, `include_all`, `search` и `limit`. При ошибке редактирования используется fallback send-before-delete.

## Проверка

- Юнит-тесты в `tests/test_model_picker.py` и `tests/test_session_list_policy.py`:
  - Редактирование `PUT /messages` с inline-клавиатурой при пагинации моделей, выборе провайдера, возврате и обновлении `/sessions`.
  - Переход на `_post_interactive` с последующим `delete_message` при ошибке `_edit_interactive`.
  - Сохранение старого сообщения и откат состояния при сбое и `_edit_interactive`, и `_post_interactive` (с сохранением проверок владельца и устаревших callback).
