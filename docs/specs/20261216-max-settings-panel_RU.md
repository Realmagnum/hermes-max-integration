# Микроспецификация: интерактивная панель настроек `/maxsettings` (MST-001–005)

[Английская версия](20261216-max-settings-panel.md)

Статус: **Запланировано** (2026-12-16).

## Цель

Добавить доступную только владельцу интерактивную панель настроек прямо в чате (`/maxsettings`), редактируемую на месте через `_edit_interactive` (`PUT /messages`), чтобы переключать MAX-опции в рантайме без правки `.env` и перезапуска gateway (по мотивам `/settings` в `opencode-telegram-bot`).

## Контракты

- **MST-001 — Регистрация команды и авторизация:** `/maxsettings` регистрируется в `_set_bot_commands()` (27 из 32 команд MAX) и перехватывается в `adapter.py`. Открывать и менять настройки могут только авторизованные владельцы (правило fail-closed, аналогичное `_cross_session_allowed`; при `MAX_ALLOW_ALL_USERS=true` без явного списка владельцев доступ закрыт).
- **MST-002 — Рантайм-переключатели на месте:** Панель показывает текущие значения и inline-кнопки (по 1 в ряд) с префиксом `maxcfg:<interaction_id>:<action>`:
  - `table_image` — переключает `self._table_as_image` (`✅` / `❌`);
  - `table_layout` — циклически меняет `self._table_layout` (`auto` → `table` → `cards` → `auto`);
  - `voice_after_text` — переключает `self._voice_after_text` (`✅` / `❌`);
  - `resume_tail` — переключает `self._sessions_resume_full_tail` (`✅` / `❌`);
  - `sessions_all` — переключает `self._sessions_default_all` (`✅` / `❌`);
  - `close` — удаляет/нейтрализует панель и очищает состояние.
- **MST-003 — Редактирование на месте и безопасный fallback:** Каждое нажатие обновляет рантайм-атрибут адаптера (не перезаписывая секреты и `.env`), перерисовывает карточку через `_edit_interactive` в том же `message_id` с обновлением TTL и при сбое edit переходит на send-before-delete (`PCK-003`).
- **MST-004 — Привязка к владельцу, `message_id` и TTL:** Состояние привязывается через `_register_interaction("maxcfg", ...)` к `owner_user_id`, `scoped_chat`, `message_id` и TTL `900s`. Нажатия чужих пользователей, устаревших сообщений или просроченных панелей игнорируются fail-closed.
- **MST-005 — Паритет документации:** `/maxsettings` описана в `README.md`, `README_RU.md`, `docs/api.md`, `docs/api_RU.md`, `docs/features.md`, `docs/features_RU.md` и покрыта тестами в `tests/test_max_settings_panel.py`.

## Проверка

- Юнит-тесты в `tests/test_max_settings_panel.py`: авторизация владельца (открытый/закрытый бот, ЛС/группа), все 5 переключателей + `close`, редактирование `PUT /messages` на месте, fallback при ошибке edit и отказ на чужих/устаревших/просроченных callback.
