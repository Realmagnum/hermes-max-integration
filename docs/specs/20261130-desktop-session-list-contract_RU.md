# Контракт `session.list` в Desktop — микроспека

Источник: [issue #7](https://github.com/Realmagnum/hermes-max-integration/issues/7), [NousResearch/hermes-agent#159706](https://github.com/NousResearch/hermes-agent/issues/159706)
База: плагин `0a1ce954df90ccb78d72a6da82e708000a9d0690`; контракты session authority и legacy `session.list` прочитаны на v0.23.0 (`gateway/session_controls.py:567`, `tui_gateway/methods_session.py:536`) и перепроверены на 0.23.3
Цель / в границах: страница «Сессии MAX» загружается на локальном соединении Desktop («Это устройство») и показывает завершённые и активные диалоги MAX, не ломая legacy-обработчик удалённых/ssh-дашбордов.
Не цели / инварианты: без патча Core; без постраничной пагинации за пределами первой ограниченной страницы; фильтр MAX, локали, поиск, открытие сессии и вклад в статусбар не меняются.
Допущения / зависимости: authority принимает `limit` 1..200 и `scope` `live|stored`; legacy-обработчик принимает любой `limit` и отвергает неизвестные ключи вроде `scope` через `invalid_params`. Upstream #159706 может позже унифицировать обработчики; fallback остаётся корректным до этого.

| ID | Триггер / контекст | Требуемый результат | Приёмка / якоря кода | Реализация | Проверка |
|---|---|---|---|---|---|
| DSC-001 | Страница получает сессии через `host.request` | Каждый запрос использует `limit: 199`; ни один не превышает границу authority 200 | Параметры запросов проверяются в `tests/desktop_locale_harness.cjs::sessionListContracts` | Реализовано | Проверено 2026-11-30 |
| DSC-002 | Страницу обслуживает authority-обработчик | Читаются оба `scope: 'stored'` и `scope: 'live'`, строки объединяются по `id`, завершённые и активные строки MAX отображаются, не-MAX скрыты | Кейс authority в harness: видны closed и live строки MAX, строка telegram отсутствует | Реализовано | Проверено 2026-11-30 |
| DSC-003 | Legacy-обработчик отвергает authority-ключ `scope` | Страница повторяет запрос один раз с `{limit: 199}` и показывает полученные строки MAX вместо ошибки | Кейс legacy в harness проверяет последовательность двух вызовов и отрисованную строку | Реализовано | Проверено 2026-11-30 |
| DSC-004 | Происходит не параметрическая ошибка (транспорт, недоступность gateway) | Ошибка остаётся видимой на странице; fallback её не проглатывает | Кейс broken в harness проверяет `Could not load sessions: network down` | Реализовано | Проверено 2026-11-30 |
| DSC-005 | Проверяются поставляемый Desktop-entry и метаданные релиза | Node-harness исполняет сам `desktop/plugin.js`; версия 2.12.1 совпадает в `plugin.yaml`/`pyproject.toml`/changelog'ах; датированная внешняя заметка называет оба обработчика | `node tests/desktop_locale_harness.cjs`; `pytest tests/test_desktop_locale_behavior.py`; `python scripts/check-doc-claims.py` | Реализовано | Проверено 2026-11-30 |

## Доказательства и передача

- Воспроизведение на базе: `desktop/plugin.js` отправлял `{ limit: 300 }`; authority-обработчик отвергает всё выше 200 голым `invalid_params`, а `scope` по умолчанию `live`, поэтому завершённые сессии отсутствовали даже после простого clamp.
- Проверки кандидата: `node tests/desktop_locale_harness.cjs` проходит прежние кейсы локалей/состояний плюс authority, legacy-fallback и транспортную ошибку; полная Python-suite — 919 passed.
- Read-only проверка Core: authority v0.23.0, строки 567–574, и legacy, строки 536–543; в 0.23.3 authority добавляет `workspace`/`picker`, но сохраняет границу 1..200 и значения `scope` по умолчанию.
- Поддержка upstream зафиксирована в #159706: унификация для плагинов (clamp вместо отказа, имя поля, документация `scope`). Плагинный fallback от этого изменения не зависит.
- Не запускалось: живое окно Desktop и доставка MAX. Node-harness исполняет поставляемый entry с поддельным host; визуальная приёмка остаётся за автором issue.
