# Table image renderer evaluation — Micro-Spec

[Russian version](20261104-table-renderer-evaluation_RU.md)

Date: 2026-11-04. Amended: 2026-12-01. Status: CDP candidate implemented; an earlier snapshot is installed for local evaluation; release and remaining acceptance pending; SVG direction closed by user decision (not implemented or accepted). The user initially requested a Playwright-free Chromium/CDP investigation and an independent SVG-to-PNG evaluation, then chose to stop SVG work and prioritize CDP. The approved behavior uses compact content-sized tables and explicit `auto`, `table`, and `cards` layouts, with `auto` conservative toward tables. Plugin baseline: `ce3a52d9648a967d460d52cfb9d6de29069622cf`; the separate worktree does not include unrelated uncommitted changes. Core and browser versions must be recorded per experiment.

## Intent and boundaries

Evaluate the current escaped HTML/CSS rendered by an isolated headless Chromium through CDP as the active candidate for producing readable PNG tables without Playwright. SVG-to-PNG was explored historically and is closed by user decision; it is not an active candidate. Preserve table parsing, MAX image delivery, data content, and Pillow fallback. The rendered table should use compact widths derived from actual content, within safe bounds, rather than stretching to an arbitrary full-width layout. Layout selection is configured with `MAX_TABLE_LAYOUT` and `platforms.max.table_layout`; accepted modes are `auto`, `table`, and `cards`, default `auto`. In `auto`, prefer a compact table conservatively; choose cards only for few rows with multi-column text that benefits from wrapping. Explicit `table` or `cards` takes priority over auto-selection. Invalid values fall back to `auto` with a diagnostic. Automated experiments use synthetic data, disposable profiles and local-only resources; they do not send real messages or touch user browser sessions. The user separately authorized installation in the local Hermes instance and confirmed selected MAX outcomes. MAX zoom/readability and a Pillow fallback must remain usable. Local installation does not establish release readiness or cross-platform acceptance.

## Local implementation results — 2026-11-12

The isolated Chromium/CDP renderer and `auto`, `table`, `cards` layouts are implemented with content-sensitive sizing. On browser failure tables use Pillow, while explicitly requested cards retain the source as text with a diagnostic. The plugin no longer directly depends on Playwright; CDP still requires Chromium and websockets.

In an isolated Python 3.12.14 environment with minimum Core `d337b736`, 933 tests passed and 6 were skipped, including real Chromium, concurrent rendering, network/file blocking and fallback checks. `uv pip check` passed. An intermediate implementation also rendered table and card images in WSL without disabling the sandbox; that is not a validation of the final version.

A direct Python 3.14 dependency installation for Core v0.22.7 exposed a Pillow conflict between Core and browser-harness; Core's own package manager uses an override. The same metadata constraints exist in current Core v0.23.1, but a full plugin installation with that release has not been tested. At that date, outstanding work included final-version WSL and other supported-platform verification, actual MAX delivery and zoom, quality comparison and resource measurements; subsequent local MAX observations are recorded below. Production adoption is not yet validated. Historical results below apply to the dates of their respective probes.

## Contracts

| ID | Trigger / context | Required result | Acceptance evidence | Status |
|---|---|---|---|---|
| TBL-001 | Same synthetic Markdown table is rendered by baseline and candidate engines | Compare legibility and geometry for Cyrillic, mixed text, Markdown emphasis, color emoji, long/wrapped cells and multiple rows/columns; identify unsupported cases | Render the same fixture, including six columns with long cell text, through both paths; record inputs/images and inspect native scale for clipping, wrapping, font/emoji and data preservation | Planned |
| TBL-002 | Chromium/CDP candidate renders a table | Obtain a correctly bounded, compact PNG from current HTML/CSS without Playwright; size columns to actual content within explicit width/height/pixel limits; preserve density and all rows/columns | Exercise actual HTML builder using narrow and six-column long-cell fixtures; inspect PNG bounds and content; reject unbounded dimensions and clipping | Implemented locally; verification incomplete |
| TBL-003 | Browser is missing, fails, hangs or returns malformed output | Rendering fails within a bounded timeout; `auto` and `table` attempt Pillow, explicit `cards` retains a readable text list; if Pillow cannot preserve the content, retain the original table as plain text; no stale/corrupt output or leaked processes | Simulate missing binary, bad response and timeout; verify cleanup and fallback through the integration path | Implemented locally; verification incomplete |
| TBL-004 | Two renders run concurrently or a render ends | Each uses an isolated temporary profile/target; active user or agent browser sessions and existing configuration remain untouched | Concurrent runs and process/profile cleanup checks; no use of user profile or shared debugging endpoint | Implemented locally; verification incomplete |
| TBL-005 | Cells contain hostile markup, file paths or URLs or produce oversized content | Text stays escaped; renderer does not execute table-provided script, load remote resources or access unrelated local files; Chromium sandbox is not weakened; input and output dimensions/pixels are bounded; oversized or unsupported input retains source data as plain text instead of a misleading image | Injection, network/local resource isolation, oversized-input and dimension-limit checks; inspect actual browser configuration and confirm no sandbox-disabling flags | Implemented locally; verification incomplete |
| TBL-006 | SVG candidate renders the same table | Historical evaluation only; SVG direction stopped by user decision | Not accepted; closed by decision, not implemented or passed. Historical probes remain below. | Closed by user decision |
| TBL-007 | Renderer dependencies or runtime resources are compared | Measure installed incremental dependency size, browser/rasterizer presence, cold and warm timings and peak resource use where measurable; distinguish reuse from installed-from-scratch cost | Record host, versions, repetitions, method, errors and missing measurements; no unmeasured speed or memory claims | Planned |
| TBL-008 | User has minimum supported Core or a platform without the selected engine | Preserve supported behavior through an explicit dependency/compatibility policy and fallback; avoid introducing a new mandatory incompatible Core or Playwright pin | Verify minimum/current Core, Windows and available Linux/macOS; report untested platforms and plugin-loader/import/dependency-admission results | Planned |
| TBL-009 | Results are evaluated for adoption | Keep evaluation and authorized local installation distinct from release; recommend release only on recorded quality, security, dependency and operational evidence; preserve source table data and MAX zoom/readability | Record candidate decision, exact plugin/Core revisions, sample images and checks; exercise MAX zoom/readability; change a running instance only under user authorization | Planned |
| TBL-010 | User or platform configuration selects table layout | Resolve `MAX_TABLE_LAYOUT` and `platforms.max.table_layout` as `auto`, `table`, or `cards`, defaulting to `auto`; explicit selection wins; invalid values use `auto` and emit a diagnostic | Verify both configuration sources, precedence, default, invalid-value fallback and diagnostic; assert output layout for each valid explicit mode | Implemented locally; verification incomplete |
| TBL-011 | `auto` selects a layout for narrow, wide, and sparse fixtures | Choose a compact content-sized table conservatively; choose cards only when there are few rows and multiple text columns benefit from wrapping; retain every header and cell value | Use narrow numeric, six-column long-text, and few-row multi-column long-text fixtures; assert selected layout, compact bounded widths, wrapping, and exact source-data preservation | Implemented locally; verification incomplete |
| TBL-012 | CDP renderer is unavailable or fails its bounded rendering attempt | In `auto` or explicit `table`, use Pillow only when it can preserve the content; if Pillow cannot render a symbol or preserve the data, return the original Markdown table as plain text. Maintain MAX zoom/readability and report why fallback occurred. Cache identity distinguishes layout mode and rendering engine | Through the plugin path, simulate missing browser, malformed response and timeout; compare preserved cell values, verify Pillow output and diagnostic, fail closed for unsupported symbols without changing the source text, and prove table/cards and CDP/Pillow cache entries do not collide | Implemented locally; verification incomplete |
| TBL-013 | Explicit `cards` is selected but the card renderer is unavailable or fails | Never silently present a Pillow table as cards. Either produce a clearly diagnosed fallback that preserves all source data, or return the existing safe failure behavior; cache identity includes requested layout and actual engine | Force card-render failure; assert diagnostic identifies requested `cards` and actual fallback engine/layout, all headers/cells remain recoverable, and no cache collision with table output | Implemented locally; verification incomplete |

| TBL-014 | A MAX user requests a table or a tabular-data list/cards in an ordinary turn | A turn-local instruction requests Markdown table data and the appropriate `table` or `cards` marker; in this context “list” means cards, not an ordinary prose list. Do not remove fields to fit | Exercise explicit requests, corrections, negations, quoted examples and multimodal input; validate real-model compliance without claiming all paraphrases are understood | Implemented; bounded verification |
| TBL-015 | An authorized chat sends `/tablelayout` | Query or set `auto`, `table`, `cards` for that chat only; selection lasts for the adapter lifetime and does not mutate the configured global default or another chat | Test authorization, group isolation, invalid command, deduplication and concurrent sends | Implemented; automated checks |
| TBL-016 | A model response contains table-control comments | Recognized markers control only the adjacent table; remove complete unknown or inline control comments from ordinary output, preserving fenced examples | Exercise adjacency, fenced blocks, malformed/unknown comments and outgoing text | Implemented; automated checks |
| TBL-017 | A card image is created for tabular data | Deliver a copyable, row-separated plain-text representation preserving fields, values and order; label cards as `список`. A table-grid image is labelled `таблица` and has no duplicate. Explicit cards failure retains a readable text list | Check actual and cached CDP cards, auto selection, Pillow table fallback, failed cards, escaped pipes, empty values and multiple tables | Implemented; automated checks |
| TBL-018 | A card image and its copy can fit in the response | Send image and copy in a single plain message only when size and existing formatting permit; otherwise preserve Markdown and send a separate plain-text reply. No copy is lost or silently duplicated | Assert one-message example with footer, Markdown fallback, multi-image ordering and character/UTF-16 boundaries; verify final behavior in MAX | Implemented; final live acceptance pending |
| TBL-019 | Card text is too large or could split compound Unicode | Preserve complete text in a UTF-8 file when over 32,000 characters or multi-chunk text contains compound characters; retry a confirmed `attachment.not.ready` with bounded delays, and report delivery failure | Test full file contents and cleanup, retry, failure and emoji handling; verify a real MAX file upload and delivery | Implemented; live file acceptance pending |
| TBL-020 | A card title contains an extended unbroken value | Wrap without clipping; reject output exceeding configured rendering limits and retain data through fallback | Real Chromium checks wrapped geometry and fails closed for oversize input; visually inspect representative output | Implemented; browser checks, wider acceptance pending |

## Evidence and handoff

The pre-change baseline used Playwright and Pillow. The CDP implementation below was later installed in a local Hermes instance at the user's request; this is a local trial, not a released plugin or evidence of acceptance on all supported platforms. Earlier probes remain dated historical observations, not current-state claims. SVG was stopped by user decision, without acceptance. Record remaining CDP evidence and keep the backlog EN/RU aligned.


## Preliminary results 2026-11-04

- CDP: isolated Chromium and Chrome launches reached the debugging interface, but the experiment failed with `KeyError('result')` while reading the page result. No PNG was produced; TBL-002 and other CDP criteria remain unaccepted. Diagnose and repeat.
- SVG: a standalone CairoSVG prototype produced a 1960 × 8020 PNG from a synthetic 30-row, 4-column table. One rasterization took 0.916 s; emoji appeared as squares. Layout was independently implemented, and its input differs from the CDP probe, so image quality and speed cannot be compared fairly with the existing HTML path. Native Cairo dependency, portability and integration were not verified. TBL-006 and TBL-007 remain unaccepted in full.
- These are preliminary probes, not a production change. Security, fallback, cross-platform and same-input checks remain open.


## Repeat probe 2026-11-05

- On Windows, a CDP prototype without Python Playwright produced PNG from the real HTML builder at `ce3a52d`; Chromium and Chrome produced 2200 × 19788 images with 123 data rows and four columns. Cyrillic, colored emoji and HTML styling are present. The retry succeeds, but the original error's precise cause cannot be proven without the original full response.
- SVG/CairoSVG was rendered from the same HTML input: 1688 × 19260, with colored emoji and some formatting lost. Its independent layout is not CSS equivalent. One 2.106 s rasterization cannot be compared with total browser startup time.
- In this synthetic probe, hostile markup remained text; CDP reported `xss=0`, `images=0`. This is not a complete network/file isolation or sandbox test. An isolated browser profile was used and no test processes remained. Concurrency, timeout and fallback through the plugin, security and platform compatibility remain open.
- The browser PoC uses websockets; removing Playwright does not remove all dependencies or the need for Chromium. Both prototypes and their outputs are in experimental `work/cdp-probe` and `work/svg-probe` directories outside the repository; production was unchanged. TBL-001/002/006/007 are partly explored, none fully accepted.


## Isolated Core installation 2026-11-05

On Windows, the official prerequisites, repository, venv, python-deps and config stages ran for stable Hermes v0.22.7 `b200f5bc60e31588ba2cb60e288029c4a54ba5fa`, without the MAX plugin. Products (which writes the user PATH), provider setup and gateway stages were omitted; this is not a complete installer or Desktop test. Python 3.14.9; `browser-harness==0.1.13` imports, Python Playwright is absent, and Chromium 1208 (145.0.7632.6 according to file metadata) was installed separately. The PM install stage succeeded, but `uv pip check` reported browser-harness requires Pillow 12.3.0 while Pillow 13.0.0 is installed; Core applies the override. The Chromium executable exists, but its `--version` invocation failed with a crashpad error, so the new binary's launch was not proven.

The installer reused a pre-existing shared uv Python in the user profile; other identified experiment directories were redirected into work. This does not describe the running gateway.


## SVG color emoji probe 2026-11-05

CairoSVG 2.9.1 produced a PNG with five colored statuses using locally embedded Twemoji v17.0.3 SVG images. This demonstrates that colored emoji are possible without a browser, but not full Unicode coverage: sequence segmentation, fallback, local artwork and CC BY 4.0 attribution are still needed. This probe does not preserve source HTML table markup and CSS automatically. At the time, TBL-006 was only partial; it is now closed by user decision, not accepted or implemented. Full-table security and performance validation for SVG were not completed.


## WSL2 installation 2026-11-05

In an existing Ubuntu WSL2 distribution the official installer for stable Hermes v0.22.7 `b200f5bc60e31588ba2cb60e288029c4a54ba5fa` ran under a separate HOME; its noninteractive process exited 0 without system package manager calls. Python 3.14.9, browser-harness 0.1.13, Pillow 13.0.0, Chromium and CUA were installed; Python Playwright is absent. `uv pip check` found an incompatibility: browser-harness requires Pillow 12.3.0. Provider and a new Gateway were not configured. Existing services run in the WSL distribution; a separate HOME is not a fresh distribution.


## WSL2 CDP probe 2026-11-06

In a separately installed Ubuntu WSL2 environment with Core v0.22.7 `b200f5bc60e31588ba2cb60e288029c4a54ba5fa`, a copied Chromium 145.0.7632.6 was launched as an unprivileged user with writable separate HOME, XDG and profile, without `--no-sandbox`. Inheriting `HOME=/root`, inaccessible to that user, had caused a crashpad error; correcting HOME/XDG enabled CDP. This explains that specific unprivileged-user probe; the earlier root `--dump-dom` hang remains unexplained.

A CDP prototype using the Node `ws` package rendered plugin HTML-builder output at `ce3a52d`: 123 data rows, Cyrillic and colored emoji (Noto Color Emoji). The first PNG clipped the right edge; a repeat capture using the `.wrap` bounds produced 844 × 9809 pixels with an 820-pixel-wide table, and the rightmost column and last row visible. An isolated ephemeral local CDP port was used; Chromium exited after the test. Several renderer processes were checked for UID 65534, `Seccomp: 2`, and `NoNewPrivs: 1`; this is not proof of complete network or filesystem isolation.

This is a standalone experiment, not plugin integration: MAX delivery, failures and fallback, resource limits, concurrency and network/filesystem access have not been separately validated. The client uses Node `ws`; availability of a conflict-free Python transport is not yet proven. Durable test artifacts remain in the isolated WSL environment outside the repository.

## Per-chat layout control — 2026-11-29

`/tablelayout table|cards|auto` selects a layout for the current authorized chat until adapter restart. A MAX turn explicitly requesting cards or a classic table receives an instruction to produce a Markdown table and a turn-local layout marker. Model compliance and live message delivery require end-to-end validation; the marker is not a guarantee that a model will emit a table. The requested layout does not modify another chat.

Verification 2026-11-29: 959 tests passed, 6 skipped; checks cover Chromium, negated requests, chat isolation, code fences and layout consistency within one response. MAX streaming must be disabled for image delivery. The model instruction is not guaranteed to be followed; real MAX delivery still requires verification.

## Installed version verification — 2026-11-30

The user confirmed receiving a classic table image in a MAX direct message. The installed Gateway was running the updated plugin. Cards were checked in an isolated probe: an actual gpt-6.1-terra response passed through the installed Core and plugin and was rendered by Chromium; upload and send used a test transport boundary, so that probe does not establish delivery of cards in MAX.

The user also reported receiving cards in MAX. The available log was not correlated to a specific message for this check, so this is user-reported confirmation rather than independent verification of delivery time.

## List layout correction — 2026-11-30

The user confirmed that a list of tabular data means an image of cards. The correction “this is a table, not a list” selects cards; a subsequent request for a classic table selects the table. Outside fenced code, max-table control comments, including unknown values and inline comments, are removed. Two consecutive requests were checked in isolation with gpt-6-luna, the installed Core, experimental plugin and Chromium; actual MAX delivery used a test transport.

## Image caption — 2026-11-30

Card images are labelled “список” and table-grid images “таблица”. The caption reflects the actual rendered image, including auto selection, cache reuse and Pillow fallback; explicit cards failure is labelled as a text list without an image.

## Copyable card text — 2026-11-30

After successful card rendering, the source fields and values are also presented as row-separated copyable text; if explicit card rendering fails, the same list remains available as text. Table images have no duplicate. The decision follows the actual renderer result, including auto selection, cache and fallback. Long responses use normal chunking.

Clarification 2026-11-30: the copy is sent as a separate plain-text message so Markdown does not alter links or special characters. Copies longer than 32,000 characters are sent in full as a UTF-8 file.

Verification 2026-11-30: 999 tests passed and 6 were skipped, including real Chromium. Long first-column card titles wrap; oversize output fails closed rather than returning a clipped image. Escaped pipes and data rows made of dashes are preserved.

## One message with image and text — 2026-12-01

Cards and their copyable text share one plain message when the response fits within the safe limit and existing formatting is preserved. Long responses, files and complex Markdown use a separate copy to preserve the original response. Classic table images remain without a copy.

## Current implementation and acceptance snapshot — 2026-12-01

See the [work retrospective](../retrospectives/20261201-table-rendering.md) for root causes, decisions and process changes.

The working candidate is based on plugin revision `ce3a52d9648a967d460d52cfb9d6de29069622cf` plus the uncommitted changes represented by this worktree; the final immutable commit must be recorded after creation. Its local Hermes test used Core `caafe5389ae585ef77387a962aee05b1bcf17029` with a separate, uncommitted local `gateway/runtime_footer.py` copy fix. This is not a clean, unmodified-Core installation and that Core fix is not part of this plugin repository. The local Gateway was restarted with the user's authorization; the prior source-update completion remained unresolved.

On 2026-12-01, the full plugin test run recorded 1006 passed and 6 skipped using real Chromium for opt-in browser tests. These are local results for the then-dirty checkout, not CI or release evidence. Core hook, real model responses and actual Chromium were also exercised with synthetic input and a mocked MAX send/upload boundary. The user earlier reported receiving both table and cards in a real MAX direct chat and confirmed copyable card text; the final one-message image-plus-copy arrangement was verified locally through a mock transport but has not yet been confirmed in a real MAX chat. Model compliance with the turn-local instruction is not guaranteed.

Remaining acceptance: current clean Core admission/dependency resolution and CI for the immutable candidate; final Windows and WSL/Linux tests and any supported macOS environment; real MAX verification of the final one-message and long/file fallback, mobile zoom and visual readability; security/resource and performance measurements. MAX image rendering requires streaming disabled for MAX (`display.platforms.max.streaming: false`); streaming final edits are not claimed to support image generation. Do not treat skipped tests, old intermediate WSL evidence, a user report, or mocked transport as proof of the remaining checks.

On 2026-12-01 the review added a fail-closed Pillow path and preservation of the original table as text when data could be lost; automated checks passed. Full fallback acceptance and the final MAX version remain open.
