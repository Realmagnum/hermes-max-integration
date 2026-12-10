# Оставшаяся работа

[Английская версия](BACKLOG.md)

Сверено 2026-12-10 с `c36ea08`; прогон GitHub Actions CI [#48610762216](https://github.com/Realmagnum/hermes-max-integration/actions/runs/48610762216) прошёл `test-minimum-core` (Python 3.12), `test` (Python 3.14), `test-current-core` (Hermes v1.0.0 Olympus, Python 3.14), `security`, `dependency-audit` и переносимость загрузок на Ubuntu/Windows. Выполненные задачи перенесены в [CHANGELOG_RU.md](CHANGELOG_RU.md) и [docs/specs/](docs/specs/).

## Предрелизный чеклист v2.12.0

- [ ] **BUILD-01 / DOC-08 · P1 — Установка из удалённого источника и валидация релиза.** Проверить финальный кандидат `v2.12.0` через `hermes plugins validate <plugin-path> --install-deps` и убедиться в установке из удалённого источника через `hermes plugins install` на Linux/Windows/macOS. Зафиксировать точный SHA и артефакты релиза (ZIP каталога, wheel, `SHA256SUMS`).
- [ ] **BUILD-03 / MS-009 · P1 — Зелёный CI финального кандидата.** Зафиксировать финальный зелёный прогон GitHub Actions CI на теге `v2.12.0` (`test-minimum-core`, `test`, `test-current-core`, `security`, `dependency-audit` и portability).
- [ ] **CAT-02 / GRP-LIVE-01 · P1 — Живой QA на тестовом боте (`srv-test`).** Проверить в реальном чате MAX без публикации секретов и ID: (1) выбор подтверждения shell-команд (`_send_exec_approval_prompt`) с реальными вариантами; (2) разрешённые и запрещённые групповые сообщения и callback ([доказательства GRP](docs/specs/20261022-group-access_RU.md)).
- [ ] **OLY-CATALOG · P1 — Обновить pin в каталоге Hermes.** После тега `v2.12.0` обновить закреплённый SHA в `NousResearch/hermes-agent` `plugin-catalog/max-platform.yaml`.

## Планируемые улучшения (P2)

- [ ] **Получатели вложений — продолжение (вне MR-001–004):** методы URL-image (`send_image`), location и `send_buttons` сохраняют маршрутизацию только по явному префиксу. Перед расширением вывода отрицательных ID без префикса проверить эти entry points тестами. См. [границы media recipient](docs/specs/20261119-media-recipient-routing_RU.md).
- [ ] **OLY-FOLLOWUP · P2 — Последующие задачи под Hermes v1.0.0 (Olympus).** Остаток после [OLY-001–006](docs/specs/20261210-hermes-v1-olympus-compat_RU.md): (1) визуально проверить `desktop/plugin.js` в новом Desktop v1.0.0 и Webapp; (2) оценить `ctx.post_card` для карточек статуса/диагностики без хода модели; (3) перевести оставшиеся `[PRIVATE]`-импорты из `hermes_cli/data/plugin_api.json` (`ctx.redact_text`, `StandaloneSendPolicy`, хелперы `hermes_cli.setup`) на публичные аналоги без поломки Core 0.21.4.
- [ ] **TBL-FOLLOWUP · P2 — Дополнительная приёмка рендерера.** Оставшиеся проверки по [TBL](docs/specs/20261104-table-renderer-evaluation_RU.md): доставка длинного текста/файла в MAX, читаемость и зум на телефоне, замеры ресурсов и проверка чистой установки с актуальным Core. Sandbox Chromium должен оставаться включённым, streaming MAX — выключенным.
- [ ] **OPS-001–010 · P2 (Заблокировано Core) — Инструменты операций бота MAX.** Контракт подготовлен ([20261031-bot-ops-tools_RU.md](docs/specs/20261031-bot-ops-tools_RU.md)), но реализация ждёт контракта Core по идентификации вызывающего и авторизации на уровне чата; токен и allowlist сами по себе не подтверждают вызывающего.
- [ ] **Решение по PR #5 · P2 — Приоритет транскрибации MAX для голосовых.** Определиться с открытым GitHub PR #5 (`feat: prefer MAX-provided transcription for voice/audio attachments`): доработать/влить или закрыть.

## Будущие крупные подпроекты (P3)

- [ ] **MTS-001–008 · P3 — Тестовый стенд развертывания MAX.** Изолированный локальный симулятор MAX API и периодическая проверка чистой установки upstream Core + плагина. Контракт: [Micro-Spec](docs/specs/20261020-max-deployment-test-stand_RU.md); план: [план .hermes](.hermes/plans/2026-10-20_172722-max-deployment-test-stand.md).

## Закрытие задачи

Закрывайте только независимо подтверждённую работу. Обновите статус/доказательства в спеке и журнале изменений EN/RU, затем удалите выполненный пункт из этого файла.
