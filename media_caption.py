"""Caption fallback and public pre-delivery transformation for MAX media."""

import os
import re
from pathlib import PureWindowsPath

# A media path the model printed plainly ("/opt/data/photo.jpg") on its own line: it meant to show a
# file but forgot the MEDIA: marker, so the user would otherwise receive raw text instead of the file.
_BARE_MEDIA_LINE = re.compile(
    r"^\s*(/[^\s\"'<>|*?]+\.(?:jpe?g|png|webp|gif|bmp|mp4|webm|mov|mkv|mp3|m4a|ogg|opus|wav|flac|"
    r"pdf|docx?|xlsx?|pptx?|txt|csv|zip|tar|gz))\s*$",
    re.IGNORECASE,
)


def promote_bare_media_paths(text: str) -> str:
    """Rewrite a lone, existing absolute file path into a MEDIA: line Core will attach."""
    if not text:
        return text
    out: list[str] = []
    for line in text.splitlines():
        match = _BARE_MEDIA_LINE.match(line)
        if match and os.path.isfile(match.group(1)):
            out.append(f"MEDIA:{match.group(1)}")
        else:
            out.append(line)
    return "\n".join(out)


def media_caption(text: str | None, path: str | None, file_name: str | None = None) -> str:
    """Preserve authored text; otherwise expose a basename, never a directory."""
    if text and text.strip():
        return text
    source = str(file_name or path or "").strip()
    name = "" if not source or source.endswith(("/", "\\")) else PureWindowsPath(source).name
    name = "".join(c for c in name if c.isprintable()).strip()
    return name if name not in ("", ".", "..") else "File"


def transform_max_media_output(response_text: str, platform="", **_context) -> str | None:
    """Add text before Core extracts MEDIA markers; leave other platforms alone."""
    if getattr(platform, "value", platform) != "max":
        return None
    from gateway.platforms.base import BasePlatformAdapter

    original = response_text
    response_text = promote_bare_media_paths(response_text)
    promoted = response_text != original

    files, text = BasePlatformAdapter.extract_media(response_text)
    if not files or text.strip():
        # A promoted response must reach Core even though it carried no MEDIA marker before:
        # the rewritten path is the attachment request.
        return response_text if promoted else None
    # Prevent a filename from introducing another MEDIA marker into Core parsing.
    label = media_caption(None, files[0][0]).replace("MEDIA:", "MEDIA\\:")
    return f"{label}\n{response_text}"
