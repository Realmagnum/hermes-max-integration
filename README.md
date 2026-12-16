# Hermes MAX Gateway

![Hermes + MAX](assets/banner.jpg)

**Your Hermes agent, in MAX.** Streaming replies, voice messages, interactive buttons and files — with an optional Desktop sessions sidebar.

[Русский](README_RU.md) · [Setup](docs/setup.md) · [Changelog](CHANGELOG.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Hermes Core](https://img.shields.io/badge/Hermes_Core-≥0.21.4-8A2BE2)](docs/setup.md)
[![Python](https://img.shields.io/badge/Python-≥3.12-3776AB)](pyproject.toml)

## 📚 Documentation map

| Need | Read |
|---|---|
| Install, configure or diagnose | [Setup](docs/setup.md) · [Troubleshooting](docs/troubleshooting.md) |
| Understand behavior and internals | [Features](docs/features.md) · [Architecture](docs/architecture.md) · [API](docs/api.md) |
| Develop or verify a change | [Micro-Spec workflow](docs/micro-spec-development.md) · [Catalog contracts](docs/specs/20261013-catalog-review-137501.md) · [Backlog](BACKLOG.md) |

`scripts/diagnose.sh --send` sends a real message; use only an approved recipient. Offline checks and test instructions are in [setup](docs/setup.md).

## ✨ What you get

| | Capability | In your chat |
|---|---|---|
| 💬 | **Streaming replies** | Progressive edits, typing indicators and long-message chunking |
| 🔘 | **Interactive controls** | Model picker, command approvals and clarify choices, including Other |
| 📎 | **Native attachments** | Images, video, audio and documents; file-only agent replies gain a filename caption |
| 🎤 | **Voice messages** | Downloaded for Hermes Core STT; optional background voice-after-text (`MAX_VOICE_AFTER_TEXT`) |
| 📊 | **Readable tables** | Optional Markdown → PNG via isolated Chromium/CDP, with a Pillow fallback |
| 📡 | **Two transports** | Long polling by default, or HTTPS webhook with secret validation |
| 🔒 | **Access controls** | User/group allowlists and callback ownership checks |
| 🖥️ | **Desktop companion** | MAX sessions sidebar with transport/renderer status badges, EN default and RU localization |

Optional owner-only `/sessions` and `/resume` pickers require explicit owner authorization and replay the last 2 messages in full by default (`MAX_SESSIONS_RESUME_FULL_TAIL`). See [feature behavior](docs/features.md).

## 🚀 Quick start

Requires **Hermes Core ≥0.21.4** and **Python ≥3.12**. The configured minimum/baseline/current Core fixtures are recorded in [setup](docs/setup.md).

```bash
hermes plugins install Realmagnum/hermes-max-integration --enable
hermes gateway setup
```

Create a bot using the official [MAX guide](https://dev.max.ru/docs/chatbots/bots-create); setup prompts for `MAX_BOT_TOKEN` and access rules. Long polling needs no public endpoint. For webhooks, configure `MAX_WEBHOOK_URL` and `MAX_WEBHOOK_SECRET` with public HTTPS. **Check existing subscriptions before switching modes:** polling startup attempts to remove stale webhooks.

Configuration, optional dependencies and production procedures: [setup](docs/setup.md). Keep tokens and secrets out of Git.

## 📊 Tables that stay readable

Enable `MAX_TABLE_AS_IMAGE=true` to turn Markdown tables into a shareable PNG (offered by default in `hermes gateway setup`). The CDP renderer uses a locally installed Chromium (`hermes pm install chromium`) and the `websockets` Python dependency in the Hermes environment; Pillow remains the automatic fallback. Choose `auto`, `table`, or `cards` with `MAX_TABLE_LAYOUT` (default `auto`). See [renderer setup, layout modes, and fallback](docs/features.md).

**Source table:**

```markdown
| Server   | Status | Load | IP       |
|----------|--------|------|----------|
| web-01   | ✓ OK   | 23%  | 10.0.1.10 |
| web-02   | ✓ OK   | 67%  | 10.0.1.11 |
| db-main  | ✗ Down | 0%   | 10.0.2.5  |
| cache-01 | ⚠ High | 92%  | 10.0.3.1  |
```

**Example image delivered to MAX:**

![Table rendering example: colored status icons and aligned columns](assets/table_sample.png)

Useful for task lists, monitoring summaries and reports. Rendering is optional; the image above is an illustrative sample.

## 📎 Sending a file

Ask the agent to create and send a file. It returns `MEDIA:<absolute-file-path>` in its final reply; the gateway uploads the attachment. With no authored text, the plugin adds its filename, or `File` if unavailable.

Direct `hermes send -t max "MEDIA:/path/report.pdf"` and cron delivery work out of the box via `StandaloneSendPolicy` on current Hermes Core; only legacy Core `0.21.4` without `StandaloneSendPolicy` still requires accompanying text (`report.pdf MEDIA:/path/report.pdf`). See [caption contracts](docs/specs/20261013-media-caption.md).

## ⌨️ Slash commands

25 commands are registered when possible; registration failure is non-fatal (including `/panel [on|off|refresh|repin]` and `/maxsettings`).

**Core:** `/start`, `/new` (`/reset`), `/status`, `/model`, `/resume`, `/sessions`, `/help`, `/tablelayout`, `/stop`, `/config`, `/restart`.

**Additional:** `/retry`, `/undo [N]`, `/title [name]`, `/branch` (`/fork`), `/compress` (`/compact`), `/rollback [number]`, `/background` (`/bg`, `/btw`), `/agents` (`/tasks`), `/queue` (`/q`), `/topic`, `/mute`, `/context`, `/maxsettings`.

## 🛡️ Security and compatibility

- Tokens follow the active Hermes profile; webhook and callback checks fail closed. Media downloads retain host allowlisting and SSRF protection.
- The bundled Russian Trusted Root CA extends trust **only for MAX API/upload clients**. Attachment downloads use standard TLS trust.
- Local media stays under `HERMES_HOME`. No plugin telemetry or self-updating code. API endpoint: `MAX_API_BASE` (`https://platform-api2.max.ru`); official media hosts: `*.max.ru`, `*.oneme.ru`.
- CI tests against minimum Core (`0.21.4`), baseline, and Hermes Agent `v1.0.0` (Olympus), runs SAST checks, and audits plugin dependencies (`[test,tables]`) cleanly with zero advisories.

Details: [security](docs/security.md), [dated compatibility evidence](docs/external-claims.md) and [outstanding work](BACKLOG.md). Changes since `v2.11.0` are consolidated in **v2.12.0**; see the [changelog](CHANGELOG.md).

## License and credits

[MIT](LICENSE) · Built for [Hermes Agent](https://hermes-agent.nousresearch.com/docs), based on the architectural starting point of [hermes-max-platform](https://github.com/vladimiraldushin/hermes-max-platform). Thanks to [@HanenVit](https://github.com/HanenVit) for key reliability, upload, voice, and table-rendering contributions.
