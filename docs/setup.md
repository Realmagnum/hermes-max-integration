# Setup

See [group access and ID discovery](group-access.md) for trusted/mixed groups and first-install defaults.

Minimum supported Core: **>=0.21.4**. Minimum supported Python: **>=3.12** (verified on Python 3.12 with minimum Core 0.21.4 and Python 3.14 with current Core; Python 3.11 is not supported). The exact released fixture `d337b736aa1e8ebecfab043842d13e4a2d2f48a3` uses Python 3.12 because that release requires Python >=3.11,<3.14. Later baseline/current fixtures use Python 3.14. The isolated minimum-Core candidate passed its full suite and dependency compatibility checks on 2026-10-13; the dated results and limits are recorded in [catalog acceptance evidence](specs/20261013-catalog-review-137501.md).

The current suite collects **1797 tests**; `python scripts/check-doc-claims.py` verifies this count. Collection is not a test pass and does not refresh historical candidate evidence.

MAX agent replies containing only MEDIA markers receive the first filename through the public Core output hook before delivery. Direct attachment sends also use a filename, or `File` when unavailable; authored captions are preserved. See [caption contracts](specs/20261013-media-caption.md). Direct `hermes send -t max "MEDIA:/path/report.pdf"` and cron delivery work out of the box via `StandaloneSendPolicy` on current Core; only legacy Core `0.21.4` without `StandaloneSendPolicy` still requires accompanying text (`report.pdf MEDIA:/path/report.pdf`).

## Owner session picker after installation

Despite its name, `MAX_CROSS_SESSION=true` also enables the MAX-only button picker. Configure `MAX_CROSS_SESSION_USERS` explicitly. When disabled or when the caller is not an owner, `/sessions` and `/resume` remain Core commands without plugin buttons. A closed bot may use its user allowlist as the owner fallback; `MAX_ALLOW_ALL_USERS=true` disables that fallback. Never grant cross-platform history access to every visitor.

```bash
MAX_CROSS_SESSION=true
MAX_CROSS_SESSION_USERS=OWNER_MAX_USER_ID
MAX_SESSIONS_LIMIT=10
MAX_SESSIONS_DEFAULT_ALL=false
```

Replace `OWNER_MAX_USER_ID` with your ID. Save settings through the normal profile configuration path and apply them with an authorized gateway restart. Do not change general bot access to obtain buttons. Import/doctor and health do not prove command routing. In the same Python environment and profile as the gateway, run:

```bash
python scripts/check-session-routing.py --user-id OWNER_MAX_USER_ID --load-profile-env
```

Expect `handler=plugin`, `reason=owner_picker_ready`, `dispatch_matches_policy=true` and exit 0 (JSON output). The command uses Core configuration/registry and checks four commands through dispatch, replacing the session handler before history reads or delivery. `--load-profile-env` explicitly reads the active profile .env through Core; shell environment retains priority. Without it, supply the already-loaded profile settings. This checks a new isolated process, not the running gateway memory or button delivery; follow it with a real `/sessions` at the bot. It never enables the feature automatically or prints IDs/secrets.

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `MAX_BOT_TOKEN` | ✅ | — | MAX bot token |
| `MAX_WEBHOOK_HOST` | ❌ | `0.0.0.0` | Webhook host |
| `MAX_WEBHOOK_PORT` | ❌ | `8646` | Webhook port |
| `MAX_WEBHOOK_PATH` | ❌ | `/max/webhook` | Webhook path |
| `MAX_WEBHOOK_SECRET` | ❌ | — | Secret for `X-Max-Bot-Api-Secret` |
| `MAX_WEBHOOK_URL` | ❌ | — | Public HTTPS URL (enables webhook mode) |
| `MAX_ALLOWED_USERS` | ❌ | — | User whitelist (comma-separated) |
| `MAX_ALLOW_ALL_USERS` | ❌ | `false` | Allow all users |
| `MAX_GROUP_ALLOWED_USERS` | ❌ | — | Users allowed in groups |
| `MAX_GROUP_ALLOWED_CHATS` | ❌ | — | Groups allowed for bot |
| `MAX_GROUP_ADMIN_USERS` | ❌ | — | Explicit group admin user IDs allowed to change group approvals/YOLO/mute/status panel; empty denies group admin actions |
| `MAX_TABLE_AS_IMAGE` | ❌ | `false` | Render tables as PNG (local Chromium via CDP; Pillow fallback). Dense Pillow tables may use up to 3600 px of width without shrinking type; tables that fit no layout fall back to text. |
| `MAX_TABLE_LAYOUT` | ❌ | `auto` | Layout: `auto`, `table`, or `cards`; overrides `platforms.max.table_layout` |
| `MAX_HOME_CHANNEL` | ❌ | — | Default channel for cron/send_message |
| `MAX_HOME_CHANNEL_NAME` | ❌ | — | Default channel name |
| `MAX_CROSS_SESSION` | ❌ | `false` | Owner-only session picker with buttons, including MAX-only mode; disabled uses Core commands |
| `MAX_CROSS_SESSION_USERS` | ❌ | — | Owners allowed to use cross-platform sessions |
| `MAX_SESSIONS_LIMIT` | ❌ | `10` | List/search count: integer 1–20; invalid values use 10 with a warning |
| `MAX_SESSIONS_DEFAULT_ALL` | ❌ | `false` | Plain /sessions lists all platforms when true; otherwise MAX only |
| `MAX_SESSIONS_RESUME_FULL_TAIL` | ❌ | `true` | Replay last 2 full user/assistant messages after `/sessions` button switch (chunked <= 3600 chars, no auto-TTS) |
| `MAX_DISABLE_LINK_PREVIEW` | ❌ | `false` | Append `disable_link_preview=true` to outbound `POST /messages` to suppress URL preview cards |
| `MAX_QUIET_HOURS` | ❌ | — | Local `HH:MM-HH:MM` window (e.g. `23:00-08:00`) sending messages with `notify=false` |
| `MAX_RATE_PER_CHAT` | ❌ | `2.0` | Per-chat outbound rate limit (req/s); `priority="critical"` bypasses per-chat pacing |
| `MAX_RATE_GLOBAL` | ❌ | `30.0` | Global outbound rate limit across all chats (req/s, MAX API ceiling) |
| `MAX_TABLE_CSV_MIN_ROWS` | ❌ | `0` | Export UTF-8-SIG `.csv` companion file when a Markdown table has `>= N` data rows (`0` = off) |
| `MAX_GROUP_POLICY` | ❌ | `allowlist` | Group policy: `allowlist`, `closed` or `open` |
| `MAX_WEBHOOK_INSECURE_DEV` | ❌ | `false` | Allow a secretless webhook only on loopback for development |
| `MAX_EDIT_THROTTLE` | ❌ | `0.2` | Minimum interval between streaming edits of one message |
| `MAX_STATUS_PANEL` | ❌ | `true` | Enable per-chat pinned/anchored session status panel with quick-action buttons |
| `MAX_STATUS_PANEL_INTERVAL` | ❌ | `60` | Periodic refresh interval in seconds for active status panels (`0` = event-only, `10..86400`) |
| `MAX_STATUS_PANEL_DM_MODE` | ❌ | `anchor` | Status panel mode in DM chats where MAX API has no pin: `anchor`, `repost`, or `off` |
| `MAX_STATUS_PANEL_AUTO_CREATE` | ❌ | `true` | Automatically create the status panel on first DM activity when `MAX_STATUS_PANEL=true`; group cards are never auto-created and need an explicit `/panel on` |
| `MAX_DEDUP_TTL` | ❌ | `300` | Incoming-event deduplication TTL in seconds |
| `MAX_DEDUP_MAX` | ❌ | `5000` | Maximum number of deduplication keys |
| `MAX_QUEUE_MAXSIZE` | ❌ | `1000` | Maximum incoming-event queue size |
| `MAX_MAX_CONCURRENCY` | ❌ | `8` | Incoming-event handling concurrency |
| `MAX_OVERLOAD_POLICY` | ❌ | `drop_oldest` | Queue policy: `drop_oldest` or `drop_newest` |
| `MAX_DOWNLOAD_ALLOWED_HOSTS` | ❌ | — | Strict operator download-host allowlist |
| `MAX_TRUSTED_DOWNLOAD_HOSTS` | ❌ | `.max.ru,.oneme.ru` | HTTPS hosts eligible for `Authorization` |
| `MAX_INBOUND_MEDIA_MAX_BYTES` | ❌ | `52428800` | Per-inbound-attachment byte limit |
| `MAX_INBOUND_MEDIA_TOTAL_BYTES` | ❌ | `104857600` | Per-update aggregate attachment byte limit |
| `MAX_INBOUND_MEDIA_MAX_ATTACHMENTS` | ❌ | `10` | Per-update attachment count limit |
| `MAX_INBOUND_MEDIA_TIMEOUT` | ❌ | `60` | Inbound-media download timeout in seconds |
| `MAX_INBOUND_MEDIA_CONCURRENCY` | ❌ | `4` | Inbound-media download concurrency |
| `MAX_MEDIA_READY_ATTEMPTS` | ❌ | `8` | Outbound attachment readiness attempts (1–12); HTTP 400 attachment.not.ready only |
| `MAX_MEDIA_READY_TIMEOUT` | ❌ | `90` | Readiness budget including POST time, seconds (0.1–300), after upload |
| `MAX_VOICE_AFTER_TEXT` | ❌ | `false` | Send reply text first and synthesize/deliver auto-voice in the background |
| `MAX_VOICE_INBOUND_TTL` | ❌ | `1800` | Seconds to remember an inbound voice message for `voice_only` auto-TTS scope |
| `MAX_VOICE_FAILURE_NOTICE` | ❌ | `false` | Send a short plain chat notice when background voice synthesis or upload fails |
| `MAX_MESSAGE_MERGE_MS` | ❌ | `0` | Inbound debounce window in ms (`0..5000`, `0` = off) to coalesce rapid same-user messages/photos into one turn |

## Internal Constants

| Constant | Value | Purpose |
|---|---|---|
| API base URL | `platform-api2.max.ru` | MAX API address; not an environment setting |
| Message length limit | `4000` | Maximum text length in one message |
| Outbound file limit | `50 * 1024 * 1024` | Outbound file limit |
| Webhook body limit | `1_048_576` | Maximum webhook request-body size |
| Poll timeout | `POLL_TIMEOUT` | Base polling timeout |
| Table column cap | `38` | Text-table column limit |
| Table PNG width | `1200` | PNG-table canvas width |

## Keys in the `platforms.max` block

YAML keys are promoted to adapter `extra`; environment values take precedence.

| Key in the `platforms.max` block | Environment equivalent | Purpose |
|---|---|---|
| `token` | `MAX_BOT_TOKEN` | Bot token |
| `host` | `MAX_WEBHOOK_HOST` | Webhook host |
| `port` | `MAX_WEBHOOK_PORT` | Webhook port |
| `path` | `MAX_WEBHOOK_PATH` | Webhook path |
| `webhook_secret` | `MAX_WEBHOOK_SECRET` | Webhook secret |
| `webhook_url` | `MAX_WEBHOOK_URL` | Public webhook URL |
| `webhook_insecure_dev` | `MAX_WEBHOOK_INSECURE_DEV` | Allow secretless webhook only on loopback for development |
| `allowed_users` | `MAX_ALLOWED_USERS` | User allowlist |
| `allow_all_users` | `MAX_ALLOW_ALL_USERS` | Explicitly allow all users |
| `group_policy` | `MAX_GROUP_POLICY` | Group policy: `allowlist`, `closed` or `open` |
| `group_allow_from` | `MAX_GROUP_ALLOWED_USERS` | Allowed group users |
| `group_allow_chats` | `MAX_GROUP_ALLOWED_CHATS` | Allowed groups |
| `group_allow_admin_from` | `MAX_GROUP_ADMIN_USERS` | Explicit group admin IDs for approvals/YOLO/mute/status panel; list or comma-separated (empty = none) |
| `cross_session` | `MAX_CROSS_SESSION` | Enable cross-platform sessions |
| `cross_session_users` | `MAX_CROSS_SESSION_USERS` | Owners allowed to use cross-platform sessions |
| `sessions_limit` | `MAX_SESSIONS_LIMIT` | List/search count, default 10 |
| `sessions_default_all` | `MAX_SESSIONS_DEFAULT_ALL` | All platforms by default, default false |
| `sessions_resume_full_tail` | `MAX_SESSIONS_RESUME_FULL_TAIL` | Replay last 2 full user/assistant messages after `/sessions` switch (default true) |
| `disable_link_preview` | `MAX_DISABLE_LINK_PREVIEW` | Suppress URL preview cards on outbound messages (default false) |
| `quiet_hours` | `MAX_QUIET_HOURS` | Local `HH:MM-HH:MM` silent-push window (`notify=false`) |
| `rate_per_chat` | `MAX_RATE_PER_CHAT` | Per-chat outbound rate limit in req/s (default 2.0) |
| `rate_global` | `MAX_RATE_GLOBAL` | Global outbound rate limit in req/s (default 30.0) |
| `table_csv_min_rows` | `MAX_TABLE_CSV_MIN_ROWS` | Minimum data rows to also attach `table-N.csv` (`0` = off) |
| `home_channel` | `MAX_HOME_CHANNEL` | cron/send_message target |
| `table_as_image` | `MAX_TABLE_AS_IMAGE` | Render markdown tables as PNG |
| `table_layout` | `MAX_TABLE_LAYOUT` | Table layout: `auto`, `table`, or `cards` (default `auto`) |
| `edit_throttle` | `MAX_EDIT_THROTTLE` | Minimum streaming-edit interval |
| `status_panel` | `MAX_STATUS_PANEL` | Enable per-chat session status panel with quick-action buttons |
| `status_panel_interval` | `MAX_STATUS_PANEL_INTERVAL` | Periodic refresh interval in seconds (`0` = event-only) |
| `status_panel_dm_mode` | `MAX_STATUS_PANEL_DM_MODE` | DM panel mode (`anchor` / `repost` / `off`) |
| `status_panel_auto_create` | `MAX_STATUS_PANEL_AUTO_CREATE` | Auto-create panel on first DM activity (group cards require `/panel on`) |
| `media_ready_attempts` | `MAX_MEDIA_READY_ATTEMPTS` | Maximum attachment-not-ready send attempts (default 8, cap 12) |
| `media_ready_timeout` | `MAX_MEDIA_READY_TIMEOUT` | Overall attachment-readiness budget in seconds (default 90, cap 300) |
| `dedup_ttl` | `MAX_DEDUP_TTL` | Incoming-event deduplication TTL |
| `overload_policy` | `MAX_OVERLOAD_POLICY` | Queue behavior under overload |
| `download_allowed_hosts` | `MAX_DOWNLOAD_ALLOWED_HOSTS` | Strict operator download-host allowlist |
| `trusted_download_hosts` | `MAX_TRUSTED_DOWNLOAD_HOSTS` | HTTPS hosts eligible for `Authorization` |
| `inbound_media_max_bytes` | `MAX_INBOUND_MEDIA_MAX_BYTES` | Per-inbound-attachment limit |
| `inbound_media_total_bytes` | `MAX_INBOUND_MEDIA_TOTAL_BYTES` | Per-update aggregate attachment limit |
| `inbound_media_max_attachments` | `MAX_INBOUND_MEDIA_MAX_ATTACHMENTS` | Per-update attachment count limit |
| `inbound_media_timeout` | `MAX_INBOUND_MEDIA_TIMEOUT` | Inbound-media download timeout |
| `inbound_media_concurrency` | `MAX_INBOUND_MEDIA_CONCURRENCY` | Inbound-media download concurrency |
| `voice_after_text` | `MAX_VOICE_AFTER_TEXT` | Send reply text before background voice synthesis |
| `message_merge_ms` | `MAX_MESSAGE_MERGE_MS` | Debounce window in ms (`0..5000`, default `0` = off) for inbound message/album coalescing |

`platforms.max.media_ready_attempts` and `platforms.max.media_ready_timeout`
map to the corresponding `MAX_MEDIA_READY_*` variables above. Environment takes
precedence. Invalid or below-minimum values use defaults; above-maximum values are capped.

## Connection Modes

The plugin supports two modes for receiving messages from MAX API. The mode is determined by a single variable — **`MAX_WEBHOOK_URL`**:

| `MAX_WEBHOOK_URL` | Mode | Mechanism |
|---|---|---|
| Not set (empty) | **Long polling** (default) | Cyclic `GET /updates?timeout=5&marker=...` |
| Set to HTTPS URL | **Webhook** | aiohttp server on port 8646, registration `POST /subscriptions` |

Selection happens in `connect()` with one line: `self._use_webhook = bool(self._webhook_url)`.

### Long polling (default)

```bash
# Set the token and explicit user access
MAX_BOT_TOKEN=your_token
MAX_ALLOWED_USERS=OWNER_MAX_USER_ID
```

Long polling is ideal for:
- Local development
- Testing
- Cases without public HTTPS

### Webhook

```bash
MAX_BOT_TOKEN=your_token
MAX_WEBHOOK_URL=https://your-domain.com/max/webhook
MAX_WEBHOOK_SECRET=your-secret
```

For production, MAX recommends webhook. A public HTTPS URL is required.

> **Official (dev.max.ru/docs-api, checked 2026-09-16):** MAX delivers events via Webhook only; Long Polling is rate-limited and retention-bound and "is not suitable for a production environment". Since May 25, 2026 HTTP webhooks and self-signed certificates are unsupported, the endpoint must listen on **port 443** (the port must not appear in the URL) and return HTTP 200 within 30 seconds. The plugin binds to `8646` by default, so a reverse proxy must publish it on 443 (see examples below).

## Webhook Setup

### Caddy

```caddyfile
your-domain.com {
    reverse_proxy localhost:8646
}
```

### Traefik

```yaml
http:
  routers:
    max-webhook:
      rule: "Host(`your-domain.com`)"
      service: max-gateway
  services:
    max-gateway:
      loadBalancer:
        servers:
          - url: "http://localhost:8646"
```

### Register webhook

The plugin automatically registers webhook on startup. For manual registration:

```bash
curl -X POST "https://platform-api2.max.ru/subscriptions" \
  -H "Authorization: your_token" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://your-domain.com/max/webhook",
    "update_types": ["message_created", "message_callback", "bot_started"],
    "secret": "your-secret"
  }'
```

Check subscriptions:

```bash
curl -H "Authorization: your_token" \
  https://platform-api2.max.ru/subscriptions
```

## Mode Switching

### Long polling → Webhook

```bash
# 1. Add to ~/.hermes/.env
MAX_WEBHOOK_URL=https://your-domain.com/max/webhook
MAX_WEBHOOK_SECRET=your-secret

# 2. Apply the configuration and restart the gateway using your approved service-management workflow.
# Restarting a production gateway affects live traffic.
```

On startup: `_start_webhook()` → opens `0.0.0.0:8646` → registers subscription in MAX API.

### Webhook → Long polling

Before switching, inspect current MAX subscriptions. Polling startup attempts to remove stale webhook subscriptions; this is an external state change. Obtain approval before switching a production bot or restarting its gateway.

```bash
# 1. Remove or comment MAX_WEBHOOK_URL (and MAX_WEBHOOK_SECRET)
# MAX_WEBHOOK_URL=...
# MAX_WEBHOOK_SECRET=...

# 2. Apply the configuration and restart the gateway using your approved service-management workflow.
# Restarting a production gateway affects live traffic.
```

On startup: `_start_polling()` checks `GET /subscriptions`, attempts to remove its stale webhook subscriptions, then starts `_poll_loop`.


### 🚨 Important

If a webhook subscription was registered **manually**, auto-cleanup may not find it. Inspect first and delete only with explicit authorization:

```bash
curl -X DELETE "https://platform-api2.max.ru/subscriptions?url=<URL>" \
  -H "Authorization: your_token"
```

## Security

### Webhook Secret

Secret is sent by MAX as raw value in `X-Max-Bot-Api-Secret` header, not as HMAC signature. Plugin uses `secrets.compare_digest()` for timing-safe comparison.

### Access Control

**User whitelist:**

```bash
MAX_ALLOWED_USERS=123456789,987654321
```

**Allow all:**

```bash
MAX_ALLOW_ALL_USERS=true
```

**Group policies:**

```bash
# Disable all group input
MAX_GROUP_POLICY=closed

# Allowlisted group (global user access must also match)
MAX_GROUP_POLICY=allowlist
MAX_GROUP_ALLOWED_USERS=123456789
MAX_GROUP_ALLOWED_CHATS=-1001234567890
```

## Deployment

### Systemd

```bash
# Use your deployment's approved service manager. enable/start change service state;
# confirm the target host and change window before running them.
systemctl status hermes-gateway
```

### Check

```bash
# Health check
curl http://localhost:8646/health

# Plugin status
hermes gateway status
```

## Development checks

Install the selected Hermes Core source separately, then install this checkout with `python -m pip install -e ".[test,tables]"`. Run `python -m pip check` before `python -m pytest`. CI records the exact Core revisions and uses independent environments. The plugin does not declare Hermes itself as a package dependency: Hermes supplies the application runtime.
