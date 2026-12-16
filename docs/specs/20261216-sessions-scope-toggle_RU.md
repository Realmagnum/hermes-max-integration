# Микроспецификация: переключатель скоупа на месте в `/sessions` (SSP-001–003)

[Английская версия](20261216-sessions-scope-toggle.md)

Статус: **Запланировано** (2026-12-16).

## Цель

Дать возможность переключаться между сессиями только MAX и сессиями всех платформ прямо внутри интерактивной карточки `/sessions` одним нажатием с редактированием на месте, без ручного ввода `/sessions all` или `/sessions max`.

## Контракты

- **SSP-001 — Кнопка переключения скоупа:** В `SessionsMixin._session_picker_card` (`mixins/sessions.py`), если `search` равен `None`, добавить кнопку переключения скоупа в нижний ряд рядом с `🔄 Обновить`:
  - При `include_all=False` (только MAX): кнопка `🌐 Все` с payload `session:{interaction_id}:scope`.
  - При `include_all=True` (все платформы): кнопка `🟣 MAX` с payload `session:{interaction_id}:scope`.
  - В режиме поиска (`search` задан) кнопка не показывается — поиск остаётся межплатформенным.
- **SSP-002 — Обновление на месте с инвертированным скоупом:** В `_handle_session_callback` действие `action == "scope"` проверяет и потребляет привязанную к владельцу/сообщению запись, инвертирует `new_include_all = not bool(record.get("include_all"))`, запрашивает свежий список с `limit=record.get("limit", self._sessions_limit)` и обновляет существующую карточку на месте через `_post_session_picker(..., include_all=new_include_all, edit_message_id=message_id)` (`PCK-004`). При пустом результате отправляется короткое уведомление; при сбое и edit, и fallback-отправки восстанавливается предыдущая запись взаимодействия.
- **SSP-003 — Безопасность и тесты:** Чужие пользователи, устаревшие `message_id` и некорректные `session:<id>:scope:extra` отклоняются fail-closed. Покрывается юнит-тестами в `tests/test_session_list_policy.py`.

## Проверка

- Юнит-тесты в `tests/test_session_list_policy.py`:
  - Отображение `🌐 Все` при `include_all=False`, `🟣 MAX` при `include_all=True` и скрытие в режиме `search`.
  - Нажатие `scope` инвертирует `include_all`, сохраняет `limit`, редактирует карточку на месте через `_edit_interactive` и регистрирует новый `interaction_id` на том же `message_id`.
  - Ошибка БД и двойной сбой корректно откатываются; чужие и некорректные callback отклоняются.
