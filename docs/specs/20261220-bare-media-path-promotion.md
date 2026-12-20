# Micro-Spec: Bare Media Path Promotion Before Core Extraction (BMP-001–003)

[Russian version](20261220-bare-media-path-promotion_RU.md)

Status: **Implemented** (2026-12-20).

## Goal

Some models answer in MAX with the file path alone (`/opt/data/photo.jpg`) instead of the documented `MEDIA:<path>` marker, so the user receives the path as plain text and no attachment. Promote such a lone path to a `MEDIA:` marker inside the existing public `transform_llm_output` hook, before Core extracts media, so the file is delivered while the rest of the reply stays intact.

## Contracts

- **BMP-001 — Lone path is promoted:** In `promote_bare_media_paths` (`media_caption.py`), a line that is exactly one absolute path to an **existing** file with a media/document extension (`jpg jpeg png webp gif bmp mp4 webm mov mkv mp3 m4a ogg opus wav flac pdf doc docx xls xlsx ppt pptx txt csv zip tar gz`) is rewritten to `MEDIA:<path>`. The rewritten response is returned from `transform_max_media_output` even though it carried no `MEDIA:` marker before, so Core attaches the file. Authored text around the path is preserved verbatim.
- **BMP-002 — No false attachments:** a path that is not alone on its line (mid-sentence, inside `inline code`/fences/quotes, with bullets or bold markup), a path whose extension is not a deliverable media type, and a path that does not exist on the host are **never** rewritten. Behavior for non-MAX platforms is unchanged (`None`).
- **BMP-003 — Existing caption contract unchanged:** a reply that already carries `MEDIA:` markers produces exactly the `CAP-003` result (filename caption line prepended, marker text preserved), and the transformation is idempotent — a second pass over the transformed text returns `None`. `media_caption()` behavior is untouched.

## Verification

- `tests/test_media_caption.py`:
  - parametrized promotion matrix (lone path, path under prose, mid-sentence, backticked, path plus second line) plus non-media extension and empty text;
  - `transform_max_media_output` on a real temporary file returns `photo.jpg\nMEDIA:<path>` (caption + marker) and returns `None` for `telegram`;
  - prose + path returns the rewritten text with the `MEDIA:` line, and a second pass is a no-op;
  - a missing file leaves the text untouched and the hook returns `None`.
- Existing CAP-001–005 tests continue to pass unchanged.
