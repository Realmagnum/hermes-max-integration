# Установка и конфигурация

См. [групповой доступ и получение ID](group-access_RU.md): доверенные/смешанные группы и значения первой установки.

Минимальный поддерживаемый Core: **>=0.21.4**. Минимальный поддерживаемый Python: **>=3.12** (проверено на Python 3.12 с minimum Core 0.21.4 и Python 3.14 с current Core; Python 3.11 не поддерживается). Точный релизный fixture `d337b736aa1e8ebecfab043842d13e4a2d2f48a3` использует Python 3.12: этот релиз требует Python >=3.11,<3.14. Более поздние baseline/current исходники используют Python 3.14. Изолированный кандидат с минимальным Core прошёл свою полную тестовую suite и проверку совместимости зависимостей 2026-10-13; датированные результаты и ограничения сохранены в [evidence приёмки каталога](specs/20261013-catalog-review-137501_RU.md).

Версия плагина определяется в `plugin.yaml`. Текущая suite собирает **1797 тестов**; `python scripts/check-doc-claims.py` проверяет это число. Collection не означает прохождение тестов и не обновляет историческое evidence кандидатов.

Ответы агента MAX только с MEDIA markers получают первое имя файла через публичный output hook Core до доставки. Прямая отправка вложений также использует имя файла либо `File`, если имя недоступно; авторские подписи сохраняются. См. [контракты подписей](specs/20261013-media-caption_RU.md). Прямой `hermes send -t max "MEDIA:/path/report.pdf"` и отправка из cron работают напрямую через `StandaloneSendPolicy` на актуальном Core; сопровождающий текст (`report.pdf MEDIA:/path/report.pdf`) требуется только на минимальном Core `0.21.4` без `StandaloneSendPolicy`.

## Список сессий владельца после установки

Несмотря на имя, `MAX_CROSS_SESSION=true` включает и MAX-список с кнопками. Укажите `MAX_CROSS_SESSION_USERS` явно. Если флаг выключен или пользователь не является владельцем, `/sessions` и `/resume` остаются командами Core без кнопок плагина. При закрытом боте список разрешённых пользователей служит fallback владельцев; при `MAX_ALLOW_ALL_USERS=true` fallback отключён. Не включайте межплатформенный доступ всем посетителям.

```bash
MAX_CROSS_SESSION=true
MAX_CROSS_SESSION_USERS=OWNER_MAX_USER_ID
MAX_SESSIONS_LIMIT=10
MAX_SESSIONS_DEFAULT_ALL=false
```

Замените `OWNER_MAX_USER_ID` своим ID. Сохраните настройки штатным способом профиля и примените их согласованным перезапуском gateway. Не меняйте общий доступ к боту ради кнопок. Import/doctor и health не доказывают маршрутизацию команды. В том же Python и профиле, что использует gateway, выполните:

```bash
python scripts/check-session-routing.py --user-id OWNER_MAX_USER_ID --load-profile-env
```

Ожидается `handler=plugin`, `reason=owner_picker_ready`, `dispatch_matches_policy=true` и exit 0 (вывод — JSON). Команда использует Core config/registry и проверяет dispatch четырёх команд, подменяя session handler до чтения истории и отправки сообщений. `--load-profile-env` явно читает .env активного профиля через Core; shell environment приоритетнее. Без этой опции нужны уже загруженные настройки профиля. Это проверка нового изолированного процесса, не инспекция памяти работающего gateway и не проверка доставки кнопок; после неё подтвердите реальный `/sessions` у бота. Диагностика не включает функцию автоматически и не печатает ID или секреты.

## Переменные окружения

| Переменная | Обязательно | По умолчанию | Описание |
|----------|----------|---------|-------------|
| `MAX_BOT_TOKEN` | ✅ | — | Токен бота MAX |
| `MAX_WEBHOOK_HOST` | ❌ | `0.0.0.0` | Хост webhook |
| `MAX_WEBHOOK_PORT` | ❌ | `8646` | Порт webhook |
| `MAX_WEBHOOK_PATH` | ❌ | `/max/webhook` | Путь webhook |
| `MAX_WEBHOOK_SECRET` | ❌ | — | Секрет заголовка `X-Max-Bot-Api-Secret` |
| `MAX_WEBHOOK_URL` | ❌ | — | Публичный HTTPS URL (включает webhook-режим) |
| `MAX_ALLOWED_USERS` | ❌ | — | Список разрешённых пользователей через запятую |
| `MAX_ALLOW_ALL_USERS` | ❌ | `false` | Разрешить всех пользователей |
| `MAX_GROUP_ALLOWED_USERS` | ❌ | — | Пользователи, которым разрешён доступ в группы |
| `MAX_GROUP_ALLOWED_CHATS` | ❌ | — | Группы, в которых боту разрешено работать |
| `MAX_GROUP_ADMIN_USERS` | ❌ | — | Явный список ID администраторов групп для approvals/YOLO/mute/панели; пустое значение запрещает администрирование в группах |
| `MAX_TABLE_AS_IMAGE` | ❌ | `false` | Рендерить таблицы в PNG (локальный Chromium через CDP, запасной вариант Pillow). Для плотных таблиц Pillow может расширить холст до 3600 пикселей, не уменьшая шрифт. Если ни одна раскладка не подходит, таблица отправляется текстом. |
| `MAX_TABLE_LAYOUT` | ❌ | `auto` | Режим `auto`, `table` или `cards`; перекрывает `platforms.max.table_layout` |
| `MAX_HOME_CHANNEL` | ❌ | — | Канал по умолчанию для cron/send_message |
| `MAX_HOME_CHANNEL_NAME` | ❌ | — | Имя канала по умолчанию |
| `MAX_CROSS_SESSION` | ❌ | `false` | Список сессий с кнопками для владельца, включая режим только MAX; выключено — команды Core |
| `MAX_CROSS_SESSION_USERS` | ❌ | — | Владельцы, которым разрешены кроссплатформенные сессии |
| `MAX_SESSIONS_LIMIT` | ❌ | `10` | Количество результатов списка/поиска: целое 1–20; неверное значение даёт 10 с предупреждением |
| `MAX_SESSIONS_DEFAULT_ALL` | ❌ | `false` | Обычный /sessions показывает все платформы при true; иначе только MAX |
| `MAX_SESSIONS_RESUME_FULL_TAIL` | ❌ | `true` | Подгружать в чат 2 последних сообщения `user`/`assistant` целиком после выбора сессии в `/sessions` (чанкинг <= 3600 символов, без автоозвучки) |
| `MAX_DISABLE_LINK_PREVIEW` | ❌ | `false` | Добавлять `disable_link_preview=true` в `POST /messages`, чтобы скрывать карточки предпросмотра ссылок |
| `MAX_QUIET_HOURS` | ❌ | — | Локальное окно `ЧЧ:ММ-ЧЧ:ММ` (напр. `23:00-08:00`) для отправки сообщений без звука (`notify=false`) |
| `MAX_RATE_PER_CHAT` | ❌ | `2.0` | Лимит исходящих запросов на чат (req/s); `priority="critical"` обходит per-chat задержку |
| `MAX_RATE_GLOBAL` | ❌ | `30.0` | Глобальный лимит исходящих запросов по всем чатам (req/s, потолок MAX API) |
| `MAX_TABLE_CSV_MIN_ROWS` | ❌ | `0` | Прикладывать UTF-8-SIG `.csv` к Markdown-таблицам с числом строк `>= N` (`0` = выкл.) |
| `MAX_GROUP_POLICY` | ❌ | `allowlist` | Политика групп: `allowlist`, `closed` или `open` |
| `MAX_WEBHOOK_INSECURE_DEV` | ❌ | `false` | Разрешить webhook без секрета только на loopback в разработке |
| `MAX_EDIT_THROTTLE` | ❌ | `0.2` | Минимальный интервал между streaming-правками одного сообщения |
| `MAX_STATUS_PANEL` | ❌ | `true` | Включить закрепляемую/якорную панель статуса сессии с кнопками управления для каждого чата |
| `MAX_STATUS_PANEL_INTERVAL` | ❌ | `60` | Интервал фонового обновления активных панелей в секундах (`0` = только событийно, `10..86400`) |
| `MAX_STATUS_PANEL_DM_MODE` | ❌ | `anchor` | Режим панели в личных чатах (где MAX API не поддерживает pin): `anchor`, `repost` или `off` |
| `MAX_STATUS_PANEL_AUTO_CREATE` | ❌ | `true` | Автоматически создавать панель при первой активности в личном чате, когда `MAX_STATUS_PANEL=true`; групповые карточки автоматически не создаются — нужен явный `/panel on` |
| `MAX_DEDUP_TTL` | ❌ | `300` | TTL дедупликации входящих событий в секундах |
| `MAX_DEDUP_MAX` | ❌ | `5000` | Максимальное число ключей дедупликации |
| `MAX_QUEUE_MAXSIZE` | ❌ | `1000` | Максимальный размер очереди входящих событий |
| `MAX_MAX_CONCURRENCY` | ❌ | `8` | Параллелизм обработки входящих событий |
| `MAX_OVERLOAD_POLICY` | ❌ | `drop_oldest` | Политика очереди: `drop_oldest` или `drop_newest` |
| `MAX_DOWNLOAD_ALLOWED_HOSTS` | ❌ | — | Строгий список разрешённых оператором download-хостов |
| `MAX_TRUSTED_DOWNLOAD_HOSTS` | ❌ | `.max.ru,.oneme.ru` | HTTPS-хосты, которым разрешён заголовок `Authorization` |
| `MAX_INBOUND_MEDIA_MAX_BYTES` | ❌ | `52428800` | Лимит байтов одного входящего вложения |
| `MAX_INBOUND_MEDIA_TOTAL_BYTES` | ❌ | `104857600` | Общий лимит размера вложений одного update, байт |
| `MAX_INBOUND_MEDIA_MAX_ATTACHMENTS` | ❌ | `10` | Лимит числа вложений одного update |
| `MAX_INBOUND_MEDIA_TIMEOUT` | ❌ | `60` | Таймаут загрузки входящего медиа в секундах |
| `MAX_INBOUND_MEDIA_CONCURRENCY` | ❌ | `4` | Параллелизм загрузки входящего медиа |
| `MAX_MEDIA_READY_ATTEMPTS` | ❌ | `8` | Лимит попыток отправки вложения (1–12). Повтор только при HTTP 400 с кодом `attachment.not.ready` |
| `MAX_MEDIA_READY_TIMEOUT` | ❌ | `90` | Общий лимит времени после загрузки файла, включая запросы POST (0,1–300 секунд) |
| `MAX_VOICE_AFTER_TEXT` | ❌ | `false` | Сначала отправить текст ответа, а автоозвучку синтезировать и доставить фоном |
| `MAX_VOICE_INBOUND_TTL` | ❌ | `1800` | Сколько секунд помнить входящее голосовое для режима `voice_only` |
| `MAX_VOICE_FAILURE_NOTICE` | ❌ | `false` | Отправлять короткое уведомление в чат при сбое фонового синтеза или загрузки голоса |
| `MAX_MESSAGE_MERGE_MS` | ❌ | `0` | Окно debounce в мс (`0..5000`, `0` = выкл.) для склейки быстрых серий сообщений и фото от одного пользователя |

## Внутренние константы

| Константа | Значение | Назначение |
|---|---|---|
| Базовый URL API | `platform-api2.max.ru` | Адрес MAX API, не переменная окружения |
| Лимит длины сообщения | `4000` | Максимальная длина текста одного сообщения |
| Лимит исходящего файла | `50 * 1024 * 1024` | Лимит исходящего файла |
| Лимит тела webhook | `1_048_576` | Максимальный размер тела webhook-запроса |
| Таймаут polling | `POLL_TIMEOUT` | Базовый таймаут polling |
| Лимит колонок таблицы | `38` | Лимит колонок текстовой таблицы |
| Ширина PNG таблицы | `1200` | Ширина PNG-холста таблицы |

## Ключи блока `platforms.max`

Ключи YAML передаются адаптеру в `extra`; значения переменных окружения имеют приоритет.

| Ключ в блоке `platforms.max` | Переменная окружения | Назначение |
|---|---|---|
| `token` | `MAX_BOT_TOKEN` | Токен бота |
| `host` | `MAX_WEBHOOK_HOST` | Хост webhook |
| `port` | `MAX_WEBHOOK_PORT` | Порт webhook |
| `path` | `MAX_WEBHOOK_PATH` | Путь webhook |
| `webhook_secret` | `MAX_WEBHOOK_SECRET` | Секрет webhook |
| `webhook_url` | `MAX_WEBHOOK_URL` | Публичный URL webhook |
| `webhook_insecure_dev` | `MAX_WEBHOOK_INSECURE_DEV` | Разрешить webhook без секрета только на loopback в разработке |
| `allowed_users` | `MAX_ALLOWED_USERS` | Список разрешённых пользователей |
| `allow_all_users` | `MAX_ALLOW_ALL_USERS` | Явно разрешить всех пользователей |
| `group_policy` | `MAX_GROUP_POLICY` | Политика групп: `allowlist`, `closed` или `open` |
| `group_allow_from` | `MAX_GROUP_ALLOWED_USERS` | Разрешённые пользователи групп |
| `group_allow_chats` | `MAX_GROUP_ALLOWED_CHATS` | Разрешённые группы |
| `group_allow_admin_from` | `MAX_GROUP_ADMIN_USERS` | Явные ID администраторов групп для approvals/YOLO/mute/панели; список или через запятую (пусто = никого) |
| `cross_session` | `MAX_CROSS_SESSION` | Включить кроссплатформенные сессии |
| `cross_session_users` | `MAX_CROSS_SESSION_USERS` | Владельцы, которым разрешены кроссплатформенные сессии |
| `sessions_limit` | `MAX_SESSIONS_LIMIT` | Лимит списка и поиска, по умолчанию 10 |
| `sessions_default_all` | `MAX_SESSIONS_DEFAULT_ALL` | Все платформы по умолчанию, default false |
| `sessions_resume_full_tail` | `MAX_SESSIONS_RESUME_FULL_TAIL` | Подгружать 2 последних сообщения целиком после переключения `/sessions` (по умолчанию true) |
| `disable_link_preview` | `MAX_DISABLE_LINK_PREVIEW` | Отключать карточки предпросмотра ссылок (по умолчанию false) |
| `quiet_hours` | `MAX_QUIET_HOURS` | Локальное окно `ЧЧ:ММ-ЧЧ:ММ` для тихих уведомлений (`notify=false`) |
| `rate_per_chat` | `MAX_RATE_PER_CHAT` | Лимит исходящих запросов на чат в req/s (по умолчанию 2.0) |
| `rate_global` | `MAX_RATE_GLOBAL` | Глобальный лимит исходящих запросов в req/s (по умолчанию 30.0) |
| `table_csv_min_rows` | `MAX_TABLE_CSV_MIN_ROWS` | Минимальное число строк таблицы для экспорта `table-N.csv` (`0` = выкл.) |
| `home_channel` | `MAX_HOME_CHANNEL` | Получатель cron/send_message |
| `table_as_image` | `MAX_TABLE_AS_IMAGE` | Рендерить Markdown-таблицы в PNG |
| `table_layout` | `MAX_TABLE_LAYOUT` | Режим `auto`, `table` или `cards` (по умолчанию `auto`) |
| `edit_throttle` | `MAX_EDIT_THROTTLE` | Минимальный интервал streaming-правок |
| `status_panel` | `MAX_STATUS_PANEL` | Включить панель статуса сессии с кнопками для каждого чата |
| `status_panel_interval` | `MAX_STATUS_PANEL_INTERVAL` | Интервал фонового обновления в секундах (`0` = событийно) |
| `status_panel_dm_mode` | `MAX_STATUS_PANEL_DM_MODE` | Режим панели в DM (`anchor` / `repost` / `off`) |
| `status_panel_auto_create` | `MAX_STATUS_PANEL_AUTO_CREATE` | Автосоздание панели при первой активности в DM (в группах нужен `/panel on`) |
| `media_ready_attempts` | `MAX_MEDIA_READY_ATTEMPTS` | Число попыток при неготовом вложении (по умолчанию 8, максимум 12) |
| `media_ready_timeout` | `MAX_MEDIA_READY_TIMEOUT` | Общий бюджет ожидания вложения в секундах (по умолчанию 90, максимум 300) |
| `dedup_ttl` | `MAX_DEDUP_TTL` | TTL дедупликации входящих событий |
| `overload_policy` | `MAX_OVERLOAD_POLICY` | Поведение очереди при перегрузке |
| `download_allowed_hosts` | `MAX_DOWNLOAD_ALLOWED_HOSTS` | Строгий список разрешённых оператором download-хостов |
| `trusted_download_hosts` | `MAX_TRUSTED_DOWNLOAD_HOSTS` | HTTPS-хосты, которым разрешён заголовок `Authorization` |
| `inbound_media_max_bytes` | `MAX_INBOUND_MEDIA_MAX_BYTES` | Лимит одного входящего вложения |
| `inbound_media_total_bytes` | `MAX_INBOUND_MEDIA_TOTAL_BYTES` | Общий лимит вложений одного update |
| `inbound_media_max_attachments` | `MAX_INBOUND_MEDIA_MAX_ATTACHMENTS` | Лимит числа вложений одного update |
| `inbound_media_timeout` | `MAX_INBOUND_MEDIA_TIMEOUT` | Таймаут загрузки входящего медиа |
| `inbound_media_concurrency` | `MAX_INBOUND_MEDIA_CONCURRENCY` | Параллелизм загрузки входящего медиа |
| `voice_after_text` | `MAX_VOICE_AFTER_TEXT` | Отправлять текст ответа до фонового синтеза голоса |
| `message_merge_ms` | `MAX_MESSAGE_MERGE_MS` | Окно debounce в мс (`0..5000`, по умолчанию `0` = выкл.) для склейки серийных сообщений и альбомов |

Параметрам `platforms.max.media_ready_attempts` и `platforms.max.media_ready_timeout` соответствуют переменные `MAX_MEDIA_READY_*` из таблицы. Значения из переменных окружения имеют приоритет. При некорректном значении или значении ниже минимума применяется значение по умолчанию. Значения выше максимума ограничиваются верхней границей.

## Режимы подключения

Плагин получает сообщения из MAX API в одном из двух режимов. Режим определяется переменной **`MAX_WEBHOOK_URL`**:

| `MAX_WEBHOOK_URL` | Режим | Механизм |
|---|---|---|
| Не задана или пуста | **Long polling** (по умолчанию) | Циклический `GET /updates?timeout=5&marker=...` |
| Задан HTTPS URL | **Webhook** | aiohttp-сервер на порту 8646, регистрация `POST /subscriptions` |

Режим выбирается в `connect()` одной строкой: `self._use_webhook = bool(self._webhook_url)`.

### Опрос (Long polling, по умолчанию)

```bash
# Укажите токен и явный доступ пользователя в защищённой конфигурации
MAX_BOT_TOKEN=<токен_бота>
MAX_ALLOWED_USERS=OWNER_MAX_USER_ID
```

Long polling подходит для:
- Локальной разработки
- Тестирования
- Сред, где нет публичного HTTPS

### Webhook-подключение-подключение

```bash
MAX_BOT_TOKEN=<токен_бота>
MAX_WEBHOOK_URL=https://example.org/max/webhook
MAX_WEBHOOK_SECRET=<секрет_webhook>
```

Для production MAX рекомендует webhook; ему нужен публичный HTTPS URL.

> **Официальная документация (dev.max.ru/docs-api, проверено 2026-09-16):** MAX рекомендует для production webhook; long polling ограничен rate limit и хранением событий. С 25 мая 2026 года HTTP webhook и self-signed сертификаты не поддерживаются. Endpoint должен принимать HTTPS на **порту 443** (порт не указывается в URL) и отвечать HTTP 200 в течение 30 секунд. Плагин по умолчанию слушает `8646`, поэтому reverse proxy должен публиковать его на 443.

## Настройка webhook

### Caddy

```caddyfile
example.org {
    reverse_proxy localhost:8646
}
```

### Traefik

```yaml
http:
  routers:
    max-webhook:
      rule: "Host(`example.org`)"
      service: max-gateway
  services:
    max-gateway:
      loadBalancer:
        servers:
          - url: "http://localhost:8646"
```

### Регистрация webhook

Плагин регистрирует webhook при старте. Ручная регистрация нужна только для отдельно управляемой подписки:

```bash
curl -X POST "https://platform-api2.max.ru/subscriptions" \
  -H "Authorization: your_token" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://example.org/max/webhook",
    "update_types": ["message_created", "message_callback", "bot_started"],
    "secret": "your-secret"
  }'
```

Проверьте подписки:

```bash
curl -H "Authorization: your_token" \
  https://platform-api2.max.ru/subscriptions
```

## Смена режима

### Long polling → webhook

```bash
# 1. Добавьте в ~/.hermes/.env
MAX_WEBHOOK_URL=https://example.org/max/webhook
MAX_WEBHOOK_SECRET=<секрет_webhook>

# 2. Примените настройки и перезапустите gateway утверждённым способом управления службой.
# Перезапуск production gateway влияет на live-трафик.
```

При старте `_start_webhook()` открывает `0.0.0.0:8646` и регистрирует подписку в MAX API.

### Webhook-подключение-подключение → long polling

Перед переключением проверьте текущие подписки MAX. При запуске polling плагин пытается удалить старые webhook-подписки — это изменение внешнего состояния. Для production-бота заранее согласуйте переключение.
```bash
# 1. Удалите или закомментируйте MAX_WEBHOOK_URL (и MAX_WEBHOOK_SECRET)
# MAX_WEBHOOK_URL=...
# MAX_WEBHOOK_SECRET=...

# 2. Примените настройки и перезапустите gateway утверждённым способом управления службой.
# Перезапуск production gateway влияет на live-трафик.
```

При старте `_start_polling()` проверяет `GET /subscriptions`, **автоматически удаляет** старые webhook-подписки и запускает `_poll_loop`.

### 🚨 Важно

Если webhook-подписка была создана **вручную**, автоочистка может её не найти. Удаляйте её только после проверки и согласования:

```bash
curl -X DELETE "https://platform-api2.max.ru/subscriptions?url=<URL>" \
  -H "Authorization: your_token"
```

## Безопасность

### Секрет webhook

MAX передаёт секрет как исходное значение заголовка `X-Max-Bot-Api-Secret`, а не как HMAC-подпись. Плагин сравнивает его через `secrets.compare_digest()`.

### Управление доступом

**Список разрешённых пользователей:**

```bash
MAX_ALLOWED_USERS=123456789,987654321
```

**Разрешить всех:**

```bash
MAX_ALLOW_ALL_USERS=true
```

**Политики групп:**

```bash
# Запретить весь групповой ввод
MAX_GROUP_POLICY=closed

# Группа по спискам (общий доступ пользователя тоже должен совпасть)
MAX_GROUP_POLICY=allowlist
MAX_GROUP_ALLOWED_USERS=123456789
MAX_GROUP_ALLOWED_CHATS=-1001234567890
```

## Развёртывание

### Служба Systemd-служба

```bash
# Используйте утверждённый для развёртывания менеджер служб. enable/start меняют состояние службы;
# перед запуском проверьте целевой хост и согласуйте окно работ.
systemctl status hermes-gateway
```

### Проверка

```bash
# Проверка health endpoint
curl http://localhost:8646/health

# Статус плагина
hermes gateway status
```

## Проверки при разработке

Сначала отдельно установите выбранные исходники Hermes Core, затем этот checkout командой `python -m pip install -e ".[test,tables]"`. Перед `python -m pytest` выполните `python -m pip check`. CI закрепляет точные ревизии Core и использует независимые окружения. Плагин не объявляет сам Hermes пакетной зависимостью: среду приложения предоставляет Hermes.
