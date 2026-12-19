# Тестовый стенд развёртывания MAX (`MTS-001–008`)

[English version](README.md)

Изолированный локальный (loopback-only) тестовый стенд для проверки `hermes-max-integration` против детерминированного симулятора MAX Bot API + CDN — без рабочего токена бота, реальных адресатов и публичного webhook.

> **Границы проверки:** локальный симулятор проверяет wire-контракт плагина, маршрутизацию, авторизацию, двухэтапную загрузку медиа, SSRF-защиту и обработку ошибок. Он **не** доказывает живую доставку через настоящий MAX или совместимость с будущими изменениями протокола MAX.

## Компоненты

| Файл | Назначение |
|---|---|
| `max_simulator.py` | Stateful loopback-only сервер на `aiohttp`, реализующий 15 endpoints MAX Bot API + CDN, используемых плагином, плюс управляющий API `/_stand/*` с защитой `X-Stand-Key` (сброс, постановка update в очередь, доставка webhook, просмотр запросов с замаскированным `Authorization` и N-shot инъекция ошибок). |
| `site/sitecustomize.py` | Финальная граница HTTP-транспорта; активируется только при заданной `HERMES_MAX_STAND_URL` и добавленном `test-stand/site` в `PYTHONPATH`. Перенаправляет хосты MAX API и CDN на loopback, пропускает loopback напрямую и **блокирует fail-closed все остальные внешние хосты**. Продакшен-код плагина и проверки безопасности не ослабляются. |
| `fake_llm.py` | Детерминированный loopback-only OpenAI-совместимый сервер (`/v1/models`, `/v1/chat/completions`, streaming и обычный режим) для прогонов полного gateway без реальных API-ключей. |
| `adapter_harness.py` | Изолированный дочерний процесс, загружающий неизменённый пакет плагина через `importlib` (как загрузчик Hermes) и предоставляющий loopback-управление для `run_smoke.py`. |
| `run_smoke.py` | Выполняет сценарии `MTS-002–008` против `max_simulator.py`, проверяет маскирование секретов, поддерживает `--inject-failure <ID>` и сохраняет отчёты JSON + Markdown. |
| `run_clean_install.sh` | Раннер чистой установки на Linux (`MTS-001`): скачивает upstream Hermes Core, фиксирует SHA, ставит Core и плагин через `hermes plugins install ... --enable`, падает при предупреждениях о зависимостях даже при коде `0` и запускает `run_smoke.py`. |
| `fixtures.py` | Автономные конструкторы MAX update payload и маскирование секретов (без зависимости от `pytest`). |

## Быстрый старт

Запуск автоматического smoke-набора (работает на Linux, macOS и Windows):

```bash
python test-stand/run_smoke.py --json-out report.json --md-out report.md
```

Проверка отчёта об ошибке (`MTS-008`, ненулевой код выхода):

```bash
python test-stand/run_smoke.py --inject-failure MTS-003 --json-out fail.json
```

Запуск симулятора отдельно для ручного/интерактивного тестирования:

```bash
python test-stand/max_simulator.py --port 18080 --bot-token test-tok --stand-key test-key
```

Полная чистая установка в одноразовом Linux-окружении (`MTS-001`):

```bash
bash test-stand/run_clean_install.sh --core-ref v1.0.0 --report-dir ./reports
```

## Управляющий API (`/_stand/*`)

Все управляющие endpoints требуют заголовок `X-Stand-Key` и слушают только loopback (`127.0.0.1` / `::1` / `localhost`).

| Метод и путь | Описание |
|---|---|
| `GET /_stand/health` | Проверка готовности и счётчики |
| `POST /_stand/reset` | Сброс сообщений, update'ов, подписок, загрузок, запросов и ошибок |
| `POST /_stand/updates` | Добавить один или несколько MAX update (будит ожидающие `GET /updates`) |
| `POST /_stand/deliver-webhook` | Отправить update на локальный webhook URL с опциональным `secret` |
| `GET /_stand/requests` | Получить записанные API/CDN запросы (`Authorization` всегда замаскирован) |
| `GET /_stand/state` | Снимок состояния симулятора |
| `POST /_stand/faults` | Инъекция `status`, `headers`, `body`, `delay_ms`, `soft_error` или `upload_url_override` |

## Покрытие контрактов

- `MTS-001` — `run_clean_install.sh` (чистый upstream Core + `hermes plugins install --enable` + проверка admission)
- `MTS-002` — подключение к loopback (`/me`, `/me/commands`, очистка старой подписки, 0 заблокированных внешних запросов)
- `MTS-003` — однократная доставка по polling и продвижение маркера (без повторов)
- `MTS-004` — локальный webhook с верным (`200`) и неверным (`401`/`403`) секретом
- `MTS-005` — команда и inline callback от владельца vs чужого пользователя (`/maxsettings` в группе)
- `MTS-006` — `POST`/`PUT /messages`, двухэтапная загрузка (проверка SHA-256, отсутствие утечки `Authorization` на CDN) и отклонение `https://evil.example.com/upload` продакшен-SSRF защитой
- `MTS-007` — инъекция ошибок (`401` на `/me`, восстановление после `429` на `/updates`, `500` и HTTP 200 `success: false` на `/messages`)
- `MTS-008` — очищенные от секретов JSON/Markdown отчёты с SHA плагина/Core и ненулевой код выхода при сбое
- `MTS-009` — групповой allowlist, защита `MAX_GROUP_ADMIN_USERS` и exec approval через `POST /answers` (wire-двойник `GRP-LIVE-01` / `AUD-LIVE`)
- `MTS-010` — авторизация телеметрии webhook (`/metrics`, `/health?metrics=1`) и загрузка голоса WAV→Ogg/Opus (wire-двойник `AUD-LIVE`)
- `MTS-011` — закрепление панели статуса `PUT /chats/{id}/pin`, редактирование `PUT /messages` и callback `panel:refresh` (wire-двойник `SP-LIVE`)

## Расписание

Периодическая джоба в CI по умолчанию не включена, чтобы не запускать внешние установки на общих раннерах. На выделенном изолированном Linux-раннере/VM можно запускать `test-stand/run_clean_install.sh` ежедневно через cron или отдельный GitHub Actions `schedule` workflow.
