# External and unconfirmed claims — verification register (DOC-10)

**Verification date:** 2026-09-16 (initial baseline); refreshed **2026-10-13** against released Hermes Core 0.21.4 and current MAX API specifications.
**Scope:** README / README_RU / docs/setup* claims about the MAX API and platform requirements, Telegram capabilities, and Hermes core behaviour.
**Method:** reconciled against the official MAX documentation (`dev.max.ru/docs-api`), the official Telegram Bot API documentation (`core.telegram.org/bots/api`), and actual Hermes Core sources (released minimum 0.21.4 `d337b736aa1e8ebecfab043842d13e4a2d2f48a3` and current fixture `ca13a7828acd2ba8c75e1c1d1694cbc1aee7df3f`). No production tokens or messages were used.

## 1. Change summary

| Repository claim | Verdict | Source | Change |
|---|---|---|---|
| "Telegram supports markdown tables out of the box: `\| A \| B \|` with `format=markdown`" | **False** | core.telegram.org/bots/api, Bot API 10.1 (2026-06-11) | Rewritten: classic `parse_mode` has no tables; tables only via Rich Messages / `sendRichMessage` |
| "MAX supports only `*italic*`, `**bold**`, `` `code` ``, links, headings, quotes" | **Incomplete** | dev.max.ru/docs-api, text formatting | List aligned with the official set (strikethrough, underline, mention, highlight added) |
| "MAX CDN does not validate content, guaranteeing delivery for any safe extension" | **Unsupported absolute** | dev.max.ru/docs-api/methods/POST/uploads | Removed; official format/size limits stated instead |
| "Webhook required for production" | **Confirmed** | dev.max.ru/docs-api, API recommendations | Kept, with a citation and the port 443 requirement |
| "MAX uses Russian MinCifry CA certificates" | **Partially confirmed** | dev.max.ru/docs-api, POST /subscriptions | Clarified: trusted-CA **or** MinCifry cert; as of 2026-05-25 HTTP and self-signed are rejected |
| "`display.platforms.max.fresh_final_after_seconds: 10` fixes reasoning in MAX" | **False** | core 0.21.3, `gateway/run_turn.py` | Replaced with `streaming.fresh_final_after_seconds` + a Telegram-only caveat |
| Media-only routing through Hermes | **Core-version dependent** | public platform registration contract | No Core-editing workaround is shipped |

## 2. MAX API — host and authorization

- **Host.** Since **July 19, 2026** requests must go to `https://platform-api2.max.ru` instead of `platform-api.max.ru`, and the MinCifry root certificate must be added to the trust store (dev.max.ru/docs-api/changelog-api).
  - The `MAX_API_BASE` constant has been updated to `platform-api2.max.ru` across all plugin modules. The plugin bundles the MinCifry CA certificates in `assets/certs/mincifry_bundle.pem` and configures SSLContext automatically for httpx and aiohttp.
- **Authorization.** Token-in-query is no longer supported; the `Authorization: <token>` header is required. The plugin already uses the header (`adapter.py:345` et al.) — compliant.
- **Token.** Issued when the bot is created at `business.max.ru/self` ("Чат-боты") or in the "MAX for business" mini-app.

## 3. Bot registration eligibility

Official requirements (dev.max.ru/help/platform_connection):

- Access is limited to **Russian residents**: legal entities, sole proprietors (ИП) and self-employed.
- **Individuals and non-residents cannot pass verification.**
- Bot limits: **2** for self-employed, **5** for organizations/sole proprietors.
- Profile confirmation: Gosuslugi only (self-employed) or Gosuslugi / banking services (organizations, sole proprietors).

> Documentation recommendation: state explicitly that a MAX bot requires a verified RU-resident profile — some users cannot register under platform rules.

## 4. Formatting and limits

Official Markdown set (dev.max.ru/docs-api): italic, bold, strikethrough, underline, monospace, links, mentions, highlight, headings, quotes. HTML is equivalent. **No tables** in either mode.

Limits (dev.max.ru/docs-api, POST /messages, POST /uploads):

| Parameter | Value |
|---|---|
| Message text | up to 4000 characters |
| Messages to one dialog/chat/channel | no more than 2 per second |
| Requests to `platform-api2.max.ru` | up to 30 rps (per integration, total) |
| Bot commands (`PATCH /me/commands`) | up to 32 items |
| Attachments per message | up to 12; `file` only with a keyboard attachment, 1 file per message |
| `image` | JPG/JPEG/PNG/GIF/TIFF/BMP/HEIC, ≤50 MB and ≤7680×7680 |
| `video` | MP4/MOV/MKV/WEBM, ≤250 MB |
| `audio` | MP3/WAV/M4A etc., ≤256 MB and ≤60 min |
| `file` | "common formats" (TXT, DOC, PDF etc.), ≤4 GB |

- An unsupported file type returns `File extension is forbidden`; the "guaranteed delivery for any extension" claim is false.
- `type=photo` is no longer supported — use `type=image`.
- `GET /chats` was removed in June 2026; list the bot's chats/channels via `POST /subscriptions`.

## 5. Webhook: port, TLS, CA

Official requirements (dev.max.ru/docs-api/methods/POST/subscriptions):

- The endpoint must be reachable over **HTTPS on port 443 only**; the port must not appear in the URL. The plugin binds to `8646` (`DEFAULT_WEBHOOK_PORT`), so a reverse proxy must publish it on 443 (Caddy/Traefik examples already exist in `docs/setup.md`).
- Since **May 25, 2026** HTTP webhooks and self-signed certificates are unsupported. The certificate must come from a trusted CA **or** MinCifry; CN/SAN must match the domain; the full chain must be served.
- The endpoint must return HTTP 200 within 30 seconds. Retries: up to 10 with growing intervals; no success for 8 hours → automatic unsubscribe.
- `X-Max-Bot-Api-Secret` header (when `secret` is set, 5–256 chars `[A-Za-z0-9_-]`).
- **Production = Webhook only.** Long Polling is rate- and retention-limited and is documented as unsuitable for production.
- `MAX_INSECURE_SSL` is not used by the plugin code (see DOC-02): disabling certificate validation with that flag does not work.

## 6. Telegram and native tables

- Classic modes (`Markdown`, `MarkdownV2`, `HTML`) support bold/italic/underline/strikethrough/spoiler/quote/code/links and contain no tables.
- **Bot API 10.1 (June 11, 2026)** added Rich Messages: `RichBlockTable`, `RichBlockTableCell`, the `sendRichMessage` method, and the `rich_message` field on `Message`. Tables are available only through that path.

## 7. Hermes Core >=0.21.4 — local verification

- **Reasoning / fresh-final.** The key is read only from the top-level `streaming:` section (`gateway/config.py`, `StreamingConfig.from_dict`) and applied to **Telegram only**: `gateway/run_turn.py` forces `0.0` for every other platform. The README's `display.platforms.max.fresh_final_after_seconds` shape works neither by key path nor by platform.
- **Python version matrix.** Verified across minimum Core 0.21.4 on Python 3.12 and later Core on Python 3.14 (including Hermes Agent v1.0.0, `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`, live-confirmed on `srv-test` 2026-12-10). Python 3.11 is not supported.
- **Desktop `session.list` (2026-11-30).** Desktop plugins reach two different handlers for the same method. The legacy TUI handler (`tui_gateway/methods_session.py`) accepts any `limit` and lists stored sessions; the session authority used by the local native dial (`gateway/session_controls.py`) accepts `limit` 1..200 only, defaults `scope` to `live`, and the legacy handler rejects the authority-only `scope` key. A plugin must stay at or below 200 and fall back when `scope` is refused; otherwise the page errors with `invalid_params` or silently loses completed sessions. Upstream contract request: [NousResearch/hermes-agent#159706](https://github.com/NousResearch/hermes-agent/issues/159706).
- **Interactive questions.** Native integration with Hermes Core `clarify` verified on Core 0.21.4–0.23.3 (2026-11-29): choices resolve through public `resolve_gateway_clarify`, `Other` arms text capture through `mark_awaiting_text`, and replayed or foreign callbacks cannot resolve a card. Typed-text coercion is Core-owned; the plugin never calls `attempt_text_response_for_session` / `resolve_text_response_for_session`, which Core removed in [#156130](https://github.com/NousResearch/hermes-agent/pull/156130) and shipped in v0.23.2. Where Core offers the public by-id `get_pending`, the plugin uses it to retire an answered card; on minimum Core 0.21.4 the resolver return value carries the same guard. The duplicate MessageEvent remains suppressed.
- **Media-only delivery (CLI/cron/send_message):** the plugin now declares `StandaloneSendPolicy(media=True, captionable=True)`, so Core's public `_send_to_platform` routes attachments — including media-only requests — to the registered MAX standalone sender. `hermes send -t max "MEDIA:/abs/path"` and a plain "send me file X to MAX" request from another chat now deliver; no Core edit, no output-hook workaround. A single file plus short text rides as one message with the text as its caption.

**Router verification, 2026-10-31.** Integration tests against the live Core tree use real plugin registration and Core dispatch with mocked API/CDN transports (`tests/test_core_send_router.py`). Text, text-plus-file **and media-only** requests reach the registered MAX standalone sender: the plugin opts in through `StandaloneSendPolicy(media=True, captionable=True)`, so the public router no longer rejects media-only input. Successful attachment delivery reports `media_delivered=true`; text carried as a caption reports `text_delivered=true`. Missing files, failed upload/CDN or rejected attachment messages return an error with `media_requested`, `media_sent`, `text_delivered` and `partial_delivery`; previously delivered text/files are not described as a complete success. Live MAX delivery of an image and a document through this path was confirmed on 2026-10-31 (`success: true`, `media_delivered: true`, `mid` returned).
- **Text limit.** `MAX_MESSAGE_LENGTH = 4000` in `adapter.py` matches the official MAX limit (4000 characters).

## 8. Follow-ups (outside DOC-10)

1. Media routing needs no Core change: a plugin opts in with `StandaloneSendPolicy(media=True)` on `register_platform`. Do not rewrite Core files or override private runtime objects.

## 9. Verifiability

The regression test `tests/test_doc_external_claims.py` pins the removal of the retracted absolutes and the presence of the verified wording/references in the README and setup docs (RU/EN).
