# Возможности плагина

См. [групповой доступ и получение ID](group-access_RU.md): доверенные/смешанные группы и значения первой установки.

## Распознавание голосовых (STT)

### Как это работает

Голосовые MAX приходят как аудиовложения с URL в `payload.url`. Адаптер:

1. Скачивает аудио в `$HERMES_HOME/cache/audio/` (`~/.hermes/cache/audio/`)
2. Передаёт файл в Hermes Core
3. Core распознаёт речь (Core STT) и добавляет текст к сообщению

### Настройка

Распознавание выполняет **Hermes Core** (≥ 0.21.4). Настройка находится в `config.yaml` Core:

```yaml
stt:
  enabled: true
  language: ru      # core default is "en"
  provider: local   # также openai, groq, mistral, xai, elevenlabs
```

Для интерактивной настройки используйте `hermes tools` (категория 🎙️ Speech-to-Text).

### Параметры

| Параметр | По умолчанию | Описание |
|-----------|---------|-------------|
| `enabled` | `false` | Включить распознавание в Core |
| `language` | `en` | Язык распознавания (`ru` для русской речи) |
| `provider` | `local` | STT-провайдер (`local`, `openai`, `groq`, `mistral`, `xai`, `elevenlabs`) |

### Проверка конфигурации

```bash
grep -A8 "^stt:" ~/.hermes/config.yaml
```

### Устранение неполадок

**STT возвращает пустой результат:**
- Проверьте параметры в `config.yaml`: `enabled: true`, `language: ru`
- Убедитесь, что адаптер скачал аудио: `ls -la ~/.hermes/cache/audio/`

**Локальный провайдер faster-whisper:**
- Для `provider: local` установите пакет в окружение Core: `pip install faster-whisper`
- Ошибки распознавания Core смотрите в журнале: `grep -i "transcri" ~/.hermes/logs/gateway.log`

## Таблицы-изображения

### Как это работает

Markdown-таблицы (`| A | B |\n|---|---|`) можно рендерить в PNG. Основной путь
HTML→PNG передаёт экранированный документ таблицы локально установленному
Chromium через Chrome DevTools Protocol (CDP); Python Playwright не используется.
В Python-окружении Hermes нужна зависимость `websockets`, а Chromium должен быть
заранее установлен на хосте. Если CDP-рендеринг недоступен или завершается
ошибкой, для автоматического и табличного режимов остаётся fallback Pillow.

Старая настройка `MAX_AUTO_INSTALL_PLAYWRIGHT` больше ничего не устанавливает.
Перед включением изображений установите Chromium штатными средствами Core.
В новых версиях Core плагин использует штатный поиск Chromium без установки. В
старых версиях можно задать абсолютный `AGENT_BROWSER_EXECUTABLE_PATH` или
разместить Chromium в `PATH`; при неверном явном пути загрузка не запускается.

Рендерер вычисляет компактную ширину столбцов по содержимому ячеек, переносит
длинный текст и ограничивает размеры изображения. Изображение можно увеличивать
в MAX. Ключи PNG-кэша различают выбранный режим и фактический движок.

### Режимы отображения

`MAX_TABLE_LAYOUT` задаёт `auto`, `table` или `cards` (по умолчанию `auto`).
Настройку также можно задать в `platforms.max.table_layout`; переменная окружения
имеет приоритет над значением YAML. Недопустимое значение переключается на
`auto` с диагностикой.

- **`auto`** консервативно выбирает компактную таблицу. Карточки выбираются
  только при малом числе строк, когда несколько текстовых столбцов выигрывают
  от переноса.
- **`table`** явно задаёт компактную таблицу.
- **`cards`** явно задаёт карточки и имеет приоритет над авто-выбором. При ошибке
  рендера отказ записывается в журнал, а исходные данные передаются копируемым текстовым списком,
  без незаметной замены карточек на Pillow-таблицу.

В чате MAX команды `/tablelayout table`, `/tablelayout cards` и `/tablelayout auto` задают режим для этого чата до перезапуска адаптера; `/tablelayout` показывает текущий выбор. Явная просьба на естественном языке передаётся модели как инструкция для текущего ответа. Модель должна выдать корректную Markdown-таблицу и служебную отметку режима, поэтому результат зависит от её выполнения инструкции. Для генерации изображения отключите потоковую выдачу MAX через `display.platforms.max.streaming: false`; настройки остальных платформ не меняются.

Если речь о табличных данных, просьба показать «список» означает изображение с карточками: каждая строка исходной таблицы становится отдельной карточкой. Обычные нетабличные списки остаются текстом. Неизвестные служебные комментарии таблиц вне блоков кода удаляются из исходящих сообщений.

Изображение карточек и копируемый список со всеми строками и столбцами отправляются одним сообщением обычным текстом, когда ответ помещается и существующая Markdown-разметка не теряется. В остальных случаях копия отправляется отдельным текстовым ответом. Изображение таблицы текстом не дублируется. Длинный текст делится по обычным правилам сообщений, а при объёме более 32 000 символов полностью прикладывается UTF-8-файлом, чтобы не перегружать чат. Если составные символы могут оказаться в нескольких сообщениях, тоже используется файл, чтобы не разрывать их. При известном ID отдельная копия отвечает на сообщение с изображением.

Pillow может резервно отрисовать табличный режим; явный `cards` возвращается к тексту.

### Параметры

| Параметр | Значение | Описание |
|-----------|-------|-------------|
| `MAX_TABLE_AS_IMAGE` | `false` | Включить PNG-рендеринг |
| `MAX_TABLE_LAYOUT` | `auto` | Режим `auto`, `table` или `cards`; перекрывает `platforms.max.table_layout` |

### Значки статуса

| Emoji | Unicode | Цвет | Значение |
|-------|---------|-------|---------|
| ✅ | ✅ | `#087344` | Готово |
| ❌ | ❌ | `#b42318` | Ошибка |
| ⚠️ | ⚠️ | `#9a4400` | Предупреждение |
| ⏳ | ⏳ | `#1d539e` | Ожидание |

### Устранение неполадок

**CDP-рендер таблицы недоступен:** Установите Chromium локально на хосте с
Hermes и проверьте, что `websockets` установлен в Python-окружении Hermes.
Pillow служит fallback для табличного режима; при ошибке явного `cards` таблица
возвращается к текстовому виду, а отказ записывается в журнал.

**Текст обрезан:**
- По журналу проверьте, использовался ли CDP или резервный Pillow.
- Проверьте доступные шрифты и подготовьте пример таблицы для диагностики.

**Некорректный рендеринг:**
- Используйте `draw.textlength()`, а не `wcswidth * 0.6`
- Добавьте запас 5px к ширине

## Голосовой ответ после текста

По умолчанию автоозвучка ответа (Core `voice.auto_tts`) идёт **до** отправки текста: текст ждёт
весь синтез целиком (замер 01.12.2026: ответ 2226 симв. — 183 с), а рестарт платформы внутри этого
окна роняет текст, голос же уходит позже («голос без текста»).

С `MAX_VOICE_AFTER_TEXT=true` порядок меняется: текст уходит сразу, адаптер сам озвучивает ответ
фоном и загружает аудио вторым сообщением (та же цепочка `text_to_speech_tool` → `send_voice`,
та же временная папка и удаление файла).

- Решение «говорить / не говорить» остаётся за Core: `/voice on|off|all|voice` по чату,
  `voice.auto_tts`, режим `voice_only` (голос только на голосовое входящее).
- Озвучивается только сам ответ (у него есть reply-якорь на сообщение пользователя). Сноски,
  ответы на слеш-команды, повторные доставки из ledger и внутренние запросы
  (`send(..., voice_after_text=False)`) остаются текстом.
- Сбой TTS или загрузки аудио не трогает уже доставленный текст — только строка в логе. Сам Core в чате
  о сбое голоса молчит; `MAX_VOICE_FAILURE_NOTICE=true` добавляет одну короткую записку на
  озвучку без технических деталей, различающую два случая — «⚠️ Не получилось сгенерировать голосовой ответ.» (синтез не удался) или «⚠️ Не получилось отправить сгенерированный голосовой ответ.»
  (аудио есть, но отправить не вышло); сама не озвучивается. Причина — в логе.
- На `disconnect()` незавершённые озвучки отменяются (не загружают аудио в закрытый клиент).

### Параметры

| Переменная | По умолчанию | Описание |
|---|---|---|
| `MAX_VOICE_AFTER_TEXT` | `false` | Голос после текста (текст не ждёт TTS) |
| `MAX_VOICE_INBOUND_TTL` | `1800` | Сколько секунд помним «входящее было голосовым» (для `voice_only`) |
| `MAX_VOICE_FAILURE_NOTICE` | `false` | Сообщать в чат, если голосовое не удалось доставить (Core молчит) |

## Потоковая отправка

### Как это работает

Адаптер использует `edit_message` через `PUT /messages` для потокового вывода токенов.

### Отображение reasoning

Для reasoning-моделей (DeepSeek R1, Claude Opus, Gemini Thinking) блок reasoning добавляется к итоговому ответу.

**Reasoning display:**

```yaml
# ~/.hermes/config.yaml
streaming:
  fresh_final_after_seconds: 10
```

> **Примечание:** Core читает `streaming.fresh_final_after_seconds` из секции `streaming:` (не `display.platforms.max.*`); настройка действует только для Telegram. В MAX reasoning входит в итоговое редактирование сообщения.

### Устранение неполадок

**Reasoning не отображается:**
- Проверьте модель: быстрые модели могут не выдавать reasoning
- Проверьте ошибки потоковой отправки в журналах Gateway

## Кнопки

### send_buttons()

Публичный метод отправки сообщений с inline-кнопками:

```python
await adapter.send_buttons(
    chat_id="chat:123",
    text="Выберите действие:",
    buttons=[
        {"type": "link", "text": "🌐 Site", "url": "https://example.com"},
        {"type": "callback", "text": "✅ Confirm", "payload": "confirm:123"},
        {"type": "request_contact", "text": "📞 Contact"},
    ],
)
```

### Типы кнопок

| type | Parameters | Description |
|------|------------|-------------|
| `callback` | `text`, `payload` | Inline callback |
| `link` | `text`, `url` | Open URL |
| `message` | `text`, `payload` | Pre-filled message |
| `request_contact` | `text` | Request contact |
| `request_geo_location` | `text` | Request location |

### Выбор модели

Интерактивный выбор модели с пагинацией (по 15 на страницу).

**Callback format:** `model:pick:{model}:{provider}`

**Pagination callbacks:** `model:page:{provider}:{page}`

### Подтверждение и уточнение

У адаптера нет публичного метода `adapter.clarify()`. Core вызывает `send_clarify`,
а ответ пользователя приходит callback с префиксом
`clarify:{clarify_id}:{index|other}`.

**Sending the question:**

```python
result = await adapter.send_clarify(
    chat_id="chat:123",
    question="Какой сервер?",
    choices=["web-01", "db-main"],   # None → the question is sent as plain text
    clarify_id="clr-42",
    session_key="telegram:42",
)
```

**Answer (callback):** `clarify:clr-42:0`, `clarify:clr-42:1`, …,
`clarify:clr-42:other` переводит сессию в режим свободного ввода. Обработчик —
`_handle_clarify_callback`. Подтверждение опасной команды использует префикс `exec`,
а подтверждение slash-команды — `sc` (полная таблица в `docs/api_RU.md`).

## Отправка файлов

### Загрузка в два этапа

1. `POST /uploads?type=image` → get the upload URL (`url` field) and, for
   audio/video, the `token` right away
2. `POST <url>` as a multipart form with the `data` field → get the `token`
   (for image/file)
3. `POST /messages` with `attachments: [{type: "image", payload: {token: "..."}}]`

### Allowlist для SSRF-защиты

```python
_ALLOWED_UPLOAD_HOSTS = {
    "platform-api2.max.ru",
    "platform-api.max.ru",
    "cdn.max.ru",
    "storage.max.ru",
    "upload.max.ru",
    "iu.oneme.ru",
    "fu.oneme.ru",
}
```

### Методы отправки

`_upload_send(chat_id, path, type, ...)` passes a MAX attachment type, not the
имя метода: `send_voice()` отправляет `type=audio`, `send_document()` отправляет
`type=file`.

| Method | Attachment `type` | Description |
|--------|-------------------|-------------|
| `send_voice()` | `audio` | Voice message |
| `send_video()` | `video` | Video message |
| `send_document()` | `file` | Document |
| `send_image_file()` | `image` | Image from a file (via CDN) |
| `send_image()` | `image` (`payload.url`) | Image by external URL, no upload |
| `send_multiple_images()` | `image` | Several images in one message |
| `send_animation()` | `image` | GIF (MAX sends it as an image) |

## Кроссплатформенные сессии

### Как это работает

Адаптер перехватывает `/sessions` и `/resume` до передачи в Core. По умолчанию фильтр MAX применяется в `SessionDB` до ограничения количества; архивные сессии исключены.

### Команды

| Command | Action |
|---------|--------|
| `/sessions` | До N последних MAX-сессий; все платформы при sessions_default_all=true |
| `/sessions all` | До N сессий всех платформ независимо от default |
| `/sessions max` | До N MAX-сессий независимо от default |
| `/sessions search <q>` | До N совпадений по всем платформам |
| `/resume <id>` | Switch to any session |

N задаётся `MAX_SESSIONS_LIMIT` / `sessions_limit` (по умолчанию 10, диапазон 1–20). Режим обычных `/sessions` и `/resume` без аргументов задаётся `MAX_SESSIONS_DEFAULT_ALL` / `sessions_default_all` (false). Окружение приоритетнее конфигурации. Refresh сохраняет режим, запрос и лимит исходного списка. Для переключения используйте `/resume <id>`; неизвестные аргументы `/sessions` дают подсказку. При длинном списке сокращаются заголовки и цитаты, но каждая кнопка сохраняет видимую строку.

### Настройка

```yaml
# ~/.hermes/config.yaml
platforms:
  max:
    extra:
      cross_session: true
      sessions_limit: 10
      sessions_default_all: false
      cross_session_users:
        - "OWNER_MAX_USER_ID"  # ваш MAX user_id
```

Переменная окружения: `MAX_CROSS_SESSION_USERS="OWNER_MAX_USER_ID"`.
Несмотря на имя, `MAX_CROSS_SESSION=true` включает и MAX-список с кнопками. Укажите `MAX_CROSS_SESSION_USERS` явно. Если флаг выключен или пользователь не является владельцем, `/sessions` и `/resume` остаются командами Core без кнопок плагина. При закрытом боте список разрешённых пользователей служит fallback владельцев; при `MAX_ALLOW_ALL_USERS=true` fallback отключён. Не включайте межплатформенный доступ всем посетителям.

## Интерактивная панель настроек владельца (`/maxsettings`)

Авторизованные владельцы (явный список `MAX_CROSS_SESSION_USERS` или `MAX_ALLOWED_USERS` при `MAX_ALLOW_ALL_USERS=false`; при `MAX_ALLOW_ALL_USERS=true` без явного владельца доступ закрыт) могут вызвать `/maxsettings` для переключения runtime-опций MAX на месте (`PUT /messages`, TTL `900s`, привязка к владельцу и `message_id`) без правки `.env` и перезапуска gateway: `table_image`, `table_layout` (`auto` → `table` → `cards`), `voice_after_text`, `resume_tail` и `sessions_all`.

## Склейка входящих сообщений и альбомов (`MAX_MESSAGE_MERGE_MS`)

Опциональный режим (`0` мс по умолчанию, диапазон `0..5000` мс через `MAX_MESSAGE_MERGE_MS` или `platforms.max.message_merge_ms`): при включении быстрые серии сообщений или фото от одного `(scoped_chat, user_id)` сдвигают debounce-таймер и объединяются в один `MessageEvent` (непустые тексты через `\n`, `media_urls`/`media_types` по порядку, жёсткие лимиты `5` сообщений и `4000` символов). Slash-команды (`/…`) и ответы на активный `clarify` сначала сбрасывают буфер и проходят без задержки; `disconnect()` чисто отменяет ожидающие таймеры.

## Автономная отправка

`_standalone_send()` — send messages from cron/send_message without core modification.

```bash
hermes send "text MEDIA:/file"
```

Работает через `_standalone_send` с нативной отправкой файлов.

## Боковая панель сессий Hermes Desktop

### Как это работает

The plugin includes a native UI component for Hermes Desktop — `desktop/plugin.js` (ID: `max-sessions-sidebar`).
При включении плагин автоматически добавляется в левую боковую панель Hermes Desktop.

### Возможности боковой панели

1. **Список диалогов MAX:** пользователи и группы, с которыми общались через MAX Bot API.
2. **Метрики сессий:** число сообщений и суммарный расход токенов в каждом диалоге.
3. **Время:** используется `Intl.DateTimeFormat` с выбранной пользователем локалью Desktop.
4. **Тема:** используются переменные активной темы Hermes, стили значков и карточек.

Страница сессий, уведомления и статусбар используют английский и русский наборы переводов плагина через публичный Desktop SDK. Английский применяется по умолчанию и для остальных языков; даты сохраняют выбранную пользователем локаль. При наличии `ctx.i18n.onLocaleChange` подписи команд палитры также обновляются при смене языка. В старых SDK подписи палитры сохраняют язык, активный при регистрации, до перезагрузки плагина; страница и статусбар остаются реактивными. Проверено по публичному SDK 2026-10-13: в [Hermes 0.21.4](https://github.com/NousResearch/hermes-agent/blob/v2026.9.21/apps/desktop/src/i18n/plugin-i18n.ts) этой подписки нет, а в [Hermes 0.21.5](https://github.com/NousResearch/hermes-agent/blob/v2026.9.24/apps/desktop/src/i18n/plugin-i18n.ts) она есть.

### Приёмка локализации и ограничение платформы

**CAT-01 / MS-006, проверено 2026-10-14 на установленной сборке Hermes Desktop из исходников:** версия пакета приложения `0.0.0`, коммит чистой сборки `7157422022ff06f3e632d1dd394ee1253b17ad37`, время сборки `2026-10-05T11:24:05.84Z`. `install-stamp.json` запущенного приложения указывает этот коммит; локальный checkout Core имеет тот же SHA. Из значения-заглушки `0.0.0` нельзя вывести номер релиза.

При визуальной приёмке проверены английские/русские подписи страницы, кнопки, даты и команды Cmd+K. Строки страницы/кнопок используют `usePluginI18n`; даты — `Intl.DateTimeFormat` с выбранной локалью. **Описание в Capabilities → Plugins остаётся английским при смене языка**, поскольку пакет MAX предоставляет статичные английские описания. В проверенной ревизии [runtime loader](https://github.com/NousResearch/hermes-agent/blob/7157422022ff06f3e632d1dd394ee1253b17ad37/apps/desktop/src/contrib/runtime-loader.ts#L459) копирует `plugin.description` в запись, [объединение пакетов](https://github.com/NousResearch/hermes-agent/blob/7157422022ff06f3e632d1dd394ee1253b17ad37/apps/desktop/src/app/capabilities/plugins/plugin-packages.ts#L63) сохраняет описание манифеста агента с резервным описанием Desktop, а [строка Plugins](https://github.com/NousResearch/hermes-agent/blob/7157422022ff06f3e632d1dd394ee1253b17ad37/apps/desktop/src/app/capabilities/plugins/plugins-tab.tsx#L366) напрямую выводит `pkg.description`. Этот путь не применяет i18n плагина к описаниям.

Это ограничение метаданных платформы в указанной ревизии; перевод страницы MAX завершён. MS-006 остаётся принятым. После обновления Desktop повторно проверить загрузчик, объединение пакетов и отображение строки; вывод не распространяется автоматически на все последующие версии. Условие перезагрузки палитры на старых SDK, описанное выше, — отдельная проблема.

### Автоматическая установка (единый пакет)

Виджет Desktop не требует отдельной установки:
- Механизм Unified Package в Hermes Core копирует и регистрирует `desktop/plugin.js` в каталоге плагинов Desktop.
- При обновлении плагина компонент Desktop UI синхронизируется автоматически.
