# Hermes MAX Gateway

![Hermes + MAX](assets/banner.jpg)

**Ваш агент Hermes — в MAX.** Потоковые ответы, голосовые сообщения, интерактивные кнопки и файлы; дополнительно — панель сессий в Desktop.

[English](README.md) · [Установка](docs/setup_RU.md) · [Changelog](CHANGELOG_RU.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Hermes Core](https://img.shields.io/badge/Hermes_Core-≥0.21.4-8A2BE2)](docs/setup_RU.md)
[![Python](https://img.shields.io/badge/Python-≥3.12-3776AB)](pyproject.toml)

## 📚 Карта документации

| Задача | Документ |
|---|---|
| Установить, настроить, найти причину сбоя | [Установка](docs/setup_RU.md) · [Диагностика](docs/troubleshooting_RU.md) |
| Разобраться в поведении и устройстве | [Возможности](docs/features_RU.md) · [Архитектура](docs/architecture_RU.md) · [API](docs/api_RU.md) |
| Разработать или проверить изменение | [Micro-Spec](docs/micro-spec-development_RU.md) · [Контракты каталога](docs/specs/20261013-catalog-review-137501_RU.md) · [Backlog](BACKLOG_RU.md) |

`scripts/diagnose.sh --send` отправляет реальное сообщение; используйте только одобренного адресата. Локальные проверки и запуск тестов описаны в [руководстве по установке](docs/setup_RU.md).

## ✨ Возможности

| | Возможность | В вашем чате |
|---|---|---|
| 💬 | **Потоковые ответы** | Постепенные правки, индикаторы ввода и разбиение длинных сообщений |
| 🔘 | **Интерактивное управление** | Выбор модели, подтверждение команд, варианты clarify, включая Other |
| 📎 | **Нативные вложения** | Изображения, видео, аудио и документы; ответы агента только с файлом получают подпись с его именем |
| 🎤 | **Голосовые сообщения** | Скачивание для Hermes Core STT; опциональная фоновая озвучка после текста (`MAX_VOICE_AFTER_TEXT`) |
| 📊 | **Читаемые таблицы** | Необязательный Markdown → PNG через изолированный Chromium/CDP с резервным Pillow |
| 📡 | **Два транспорта** | Long polling по умолчанию либо HTTPS webhook с проверкой секрета |
| 🔒 | **Управление доступом** | Списки пользователей/групп и проверка владельца callback |
| 🖥️ | **Desktop-компаньон** | Панель сессий MAX с бейджами транспорта и рендерера, EN по умолчанию и RU-локализация |

Необязательные интерактивные `/sessions` и `/resume` требуют явной авторизации владельца и по умолчанию подгружают в чат 2 последних сообщения выбранной сессии (`MAX_SESSIONS_RESUME_FULL_TAIL`). См. [поведение функций](docs/features_RU.md).

## 🚀 Быстрый старт

Требуются **Hermes Core ≥0.21.4** и **Python ≥3.12**. Закреплённые minimum/baseline/current версии Core указаны в [инструкции установки](docs/setup_RU.md).

```bash
hermes plugins install Realmagnum/hermes-max-integration --enable
hermes gateway setup
```

Создайте бота по официальной [инструкции MAX](https://dev.max.ru/docs/chatbots/bots-create); настройка запросит `MAX_BOT_TOKEN` и правила доступа. Long polling не требует публичного endpoint. Для webhook задайте `MAX_WEBHOOK_URL` и `MAX_WEBHOOK_SECRET` с публичным HTTPS. **Перед сменой режима проверьте подписки:** запуск polling пытается удалить прежние webhook-подписки.

Конфигурация, дополнительные зависимости и работа на сервере: [установка](docs/setup_RU.md). Не сохраняйте токены и секреты в Git.

## 📊 Таблицы, которые удобно читать

Включите `MAX_TABLE_AS_IMAGE=true`, чтобы получать Markdown-таблицы в виде PNG для пересылки (предлагается по умолчанию в `hermes gateway setup`). Рендерер CDP использует локально установленный Chromium (`hermes pm install chromium`) и Python-зависимость `websockets` в окружении Hermes; Pillow остаётся автоматическим резервным вариантом. Режим задаётся через `MAX_TABLE_LAYOUT`: `auto`, `table` или `cards` (по умолчанию `auto`). См. [настройку, режимы и fallback](docs/features_RU.md).

**Исходная таблица:**

```markdown
| Server   | Status | Load | IP       |
|----------|--------|------|----------|
| web-01   | ✓ OK   | 23%  | 10.0.1.10 |
| web-02   | ✓ OK   | 67%  | 10.0.1.11 |
| db-main  | ✗ Down | 0%   | 10.0.2.5  |
| cache-01 | ⚠ High | 92%  | 10.0.3.1  |
```

**Пример картинки, доставляемой в MAX:**

![Пример рендера таблицы: цветные статусы и ровные колонки](assets/table_sample.png)

Подходит для списков задач, мониторинга и отчётов. Рендер необязателен; выше показан демонстрационный пример.

## 📎 Отправка файла

Попросите агента создать и отправить файл. Он возвращает `MEDIA:<absolute-file-path>` в финальном ответе; gateway загружает вложение. Без авторского текста плагин добавляет имя файла либо `File`, если имя недоступно.

Прямой `hermes send -t max "MEDIA:/path/report.pdf"` и отправка из cron работают напрямую через `StandaloneSendPolicy` на актуальном Hermes Core; сопровождающий текст (`report.pdf MEDIA:/path/report.pdf`) требуется только на минимальном Core `0.21.4` без `StandaloneSendPolicy`. См. [контракты подписей](docs/specs/20261013-media-caption_RU.md).

## ⌨️ Slash-команды

При возможности регистрируются 25 команд; ошибка регистрации не мешает работе (включая `/panel [on|off|refresh|repin]` и `/maxsettings`).

**Основные:** `/start`, `/new` (`/reset`), `/status`, `/model`, `/resume`, `/sessions`, `/help`, `/tablelayout`, `/stop`, `/config`, `/restart`.

**Дополнительные:** `/retry`, `/undo [N]`, `/title [name]`, `/branch` (`/fork`), `/compress` (`/compact`), `/rollback [number]`, `/background` (`/bg`, `/btw`), `/agents` (`/tasks`), `/queue` (`/q`), `/topic`, `/mute`, `/context`, `/maxsettings`.

## 🛡️ Безопасность и совместимость

- Токены привязаны к активному профилю Hermes; webhook и callbacks проверяются с отказом при отсутствии подтверждения. Скачивание медиа сохраняет allowlist хостов и защиту от SSRF.
- Российский корневой сертификат Russian Trusted Root CA расширяет доверие **только клиентов MAX API/upload**. Скачивание вложений использует стандартное доверие TLS.
- Локальные медиа остаются в `HERMES_HOME`. Нет телеметрии и кода автообновления плагина. API endpoint: `MAX_API_BASE` (`https://platform-api2.max.ru`); официальные медиа-хосты: `*.max.ru`, `*.oneme.ru`.
- CI проверяет совместимость с минимальным Core (`0.21.4`), baseline и Hermes Agent `v1.0.0` (Olympus), выполняет SAST и чисто аудирует зависимости плагина (`[test,tables]`, 0 advisories).

Подробности: [безопасность](docs/security_RU.md), [датированные проверки совместимости](docs/external-claims_RU.md) и [оставшиеся задачи](BACKLOG_RU.md). Изменения после `v2.11.0` объединены в **v2.12.0**; см. [changelog](CHANGELOG_RU.md).

## Лицензия и благодарности

[MIT](LICENSE) · Для [Hermes Agent](https://hermes-agent.nousresearch.com/docs), на основе архитектурной отправной точки [hermes-max-platform](https://github.com/vladimiraldushin/hermes-max-platform). Благодарность [@HanenVit](https://github.com/HanenVit) за значимый вклад в надёжность доставки, загрузку файлов, озвучку и рендер таблиц.
