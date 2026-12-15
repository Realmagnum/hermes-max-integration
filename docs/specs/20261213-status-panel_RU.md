# Панель статуса сессии (Status Panel) — Micro-Spec

[English version](20261213-status-panel.md)

Источник: запрос пользователя (2026-12-13) на закрепляемую инфо-карточку сессии в каждом чате с периодическим обновлением, быстрыми кнопками управления, поддержкой личных и групповых чатов, отдельными сообщениями-пикерами и управлением через конфиг.
База: плагин `bc55e8a`; Core `70bb6d832a` (проверяется на локальном checkout Hermes Core; публичные `SessionDB` / `sessions.json` / `config.yaml` + диспетчеризация слэш-команд).
Цель / в объёме: добавить панель статуса сессии (`inline_keyboard`, включена по умолчанию с возможностью отключения через `false`) для каждого чата (группы и DM), которая отображает актуальные сведения о сессии, модели, параметрах модели (размышление), режиме апрува/YOLO и контексте, обновляется периодически и по событиям, а также содержит кнопки (`Обновить`, `Модель`, `Размышление`, `Апрув`, `Сессия`), открывающие выбор отдельными временными сообщениями.
Исключения / инварианты:
- Включена по умолчанию (`status_panel` по умолчанию `true`), с явным отключением через `status_panel: false` / `MAX_STATUS_PANEL=false` (или локально `/panel off`).
- Core не патчится; все изменения модели, размышления, апрува, YOLO и переключения сессии проходят через штатные слэш-команды Core или существующие миксины (`ModelPickerMixin`, `SessionsMixin`).
- Callback-payloads считаются недоверенными: каждый `panel:*` / `panel_appr:*` проверяет `scoped_chat`, `message_id` и права вызывающего.
- `PUT /chats/{chatId}/pin` в MAX API работает только в группах/каналах с правами админа; в DM (`user:<id>`) и при `403` закрепление мягко деградирует без сбоя панели.
- Сохраняются относительные package-imports и совместимость с plugin loader.
Предположения / зависимости:
- MAX API `PUT /chats/{chatId}/pin` принимает `{"message_id": "...", "notify": false}` (подтверждено документацией `dev.max.ru`; живая проверка в MAX остаётся ожидающей).
- `PUT /messages?message_id=...` редактирует inline-клавиатуру на месте (уже используется в `_edit_interactive` в `mixins/buttons.py`).

## Контракт поведения

| ID | Событие / контекст | Требуемый результат | Приёмка / точки кода | Реализация | Проверка |
|---|---|---|---|---|---|
| SP-001 | Конфиг и env (`status_panel`, `status_panel_interval`, `status_panel_dm_mode`, `status_panel_auto_create`) | Все 4 параметра объявлены в `plugin.yaml` (`config_schema` + `optional_env`), промаплены в `_apply_yaml_config`, читаются в `MaxAdapter.__init__` и документированы в `docs/setup.md` + `docs/setup_RU.md`. Умолчания: `status_panel=true` (отключение через `false`), `interval=60`, `dm_mode="anchor"`, `auto_create=true`. Невалидные значения безопасно откатываются к умолчаниям. | `tests/test_status_panel.py`; `scripts/check-config-reference.py` | Реализовано | Проверено (локально) |
| SP-002 | Создание, закрепление и персистентность per-chat | Каждый `scoped_chat` (`chat:<id>` или `user:<id>`) хранит собственное состояние (`message_id`, `pinned`, `enabled`, `last_hash`) с атомарной записью в `<HERMES_HOME>/state/max_status_panels.json`. В группах вызывается `PUT /chats/{chatId}/pin` (`notify: false`); `403`/ошибка не роняет панель. В DM поддерживаются режимы `anchor` (обновление на месте), `repost` (переотправка вниз после порога сообщений) и `off`. После рестарта адаптер переиспользует сохранённый `message_id`. | `mixins/status_panel.py`; `tests/test_status_panel.py` | Реализовано | Частично (живой pin в MAX ожидает проверки) |
| SP-003 | Содержимое панели и дедупликация обновлений | Карточка показывает ID/название сессии, статус (`idle`/`running`), модель и провайдер, режим размышления (`effort` + показ), режим апрува и сессионный YOLO, использование контекста (`used/total`, `%`, прогресс-бар) и время обновления. Фоновая задача обновляет активные чаты раз в `status_panel_interval` сек (при > 0); исходящие ответы/команды планируют дебаунс-обновление. Неизменный хэш пропускает `PUT /messages`, если не задан `force=True`. При `404`/ошибке редактирования карточка пересоздаётся (и перезакрепляется в группах). | `mixins/status_panel.py`; `tests/test_status_panel.py` | Реализовано | Частично (живое редактирование в MAX ожидает проверки) |
| SP-004 | Кнопки панели и отдельные сообщения-пикеры | Клавиатура содержит 5 кнопок: `Обновить`, `Модель`, `Размышление`, `Апрув`, `Сессия`. `Обновить` принудительно обновляет карточку на месте (с cooldown). `Модель`, `Размышление` и `Сессия` открывают соответствующий выбор отдельным сообщением (не затирая панель). `Апрув` открывает отдельное временное сообщение-пикер (режимы `manual`/`smart`/`off` + сессионный `YOLO`), кнопки которого отправляют `/approvals <mode>` или `/yolo` и удаляют временный пикер. | `mixins/status_panel.py`, `adapter.py`; `tests/test_status_panel.py` | Реализовано | Проверено (unit) |
| SP-005 | Безопасность callbacks и команда `/panel` | Чужой `message_id` или неавторизованный пользователь/чат для `panel:*` и `panel_appr:*` отклоняются fail-closed без изменения состояния. Команда `/panel [on\|off\|refresh\|repin]` управляет панелью текущего чата и регистрируется в `_set_bot_commands`. | `mixins/status_panel.py`, `adapter.py`; `tests/test_status_panel.py` | Реализовано | Проверено (unit) |

## Evidence и передача работы

- **2026-12-13** (незакоммиченный diff поверх плагина `bc55e8a`, Core `70bb6d832a`):
  - Изменённые файлы: `mixins/status_panel.py`, `adapter.py`, `plugin.yaml`, `docs/setup.md`, `docs/setup_RU.md`, `tests/test_status_panel.py`.
  - Unit-тесты: `pytest tests/test_status_panel.py tests/test_model_picker.py tests/test_lifecycle.py tests/test_olympus_compat.py` — **59 passed** (включая 13 новых тестов в `test_status_panel.py` для `SP-001`..`SP-005`).
  - Проверка импорта через plugin loader вне CWD репозитория (`importlib.util.spec_from_file_location`): **пройдена** (`PLUGIN_LOADER_OK`).
  - Проверки документации: `scripts/check-config-reference.py` (**пройдена**, 43/43 env + YAML), `scripts/check-ru-en-parity.py` (**пройдена**, 0 проблем), `scripts/check_docs_links.py` (**пройдена**, 0 битых ссылок), `git diff --check` (**пройдена**).
  - Остаток приёмки: живая проверка в MAX (`PUT /chats/{chatId}/pin` в группе, редактирование старой карточки `PUT /messages`, нажатие кнопок в группе и в DM).
- **2026-12-13 (включение по умолчанию)**:
  - Значение по умолчанию для `status_panel` / `MAX_STATUS_PANEL` изменено с `false` на `true` (отключение через `false`) в `adapter.py`, `mixins/status_panel.py`, `plugin.yaml`, `docs/setup.md`, `docs/setup_RU.md` и `tests/test_status_panel.py` (добавлен `test_opt_out_via_env_and_extra`).
  - Проверки: `pytest tests/test_status_panel.py tests/test_adapter.py tests/test_model_picker.py tests/test_lifecycle.py tests/test_olympus_compat.py tests/test_voice_after_text.py tests/test_send_transport_recovery.py` — **119 passed**.
  - Документация и diff: `scripts/check-config-reference.py` (**пройдена**, 48/48 env), `scripts/check-ru-en-parity.py` (**пройдена**, 0 проблем), `scripts/check_docs_links.py` (**пройдена**, 0 битых ссылок), `git diff --check` (**пройдена**).
- **2026-12-16 (доработка интеграции с Hermes Core)**:
  - Добавлены `send_choice_picker` и `_handle_choice_callback` (`choice:*`) в `mixins/status_panel.py` и `adapter.py`, чтобы `/reasoning` (и `/fast`) открывали интерактивный кнопочный пикер вместо текстового ответа.
  - Добавлен трекинг сессионного `_panel_reasoning_overrides` (для `/reasoning`, `choice:*`, `/new`, `/reset` и смены сессии) и приоритет `display.platforms.max.show_reasoning` в `_collect_status_panel_snapshot`.
  - `_read_session_entry_dict` переведён на чтение `SessionDB.load_gateway_routing_entries()` (`state.db`) в первую очередь с fallback на `sessions.json`.
  - Мгновенное принудительное обновление панели подключено в `_on_model_picked` (`mixins/models.py`) и `_handle_session_callback` (`mixins/sessions.py`).
  - Проверки: `pytest tests/test_status_panel.py` (**22 passed**), проверка импорта через plugin loader (`PLUGIN_LOADER_OK`), проверки документации и `git diff --check` (**пройдены**).
