"""Video-ID extraction.

Used by:
  - descriptions source (free-text links)
  - Wayback source (archived HTML / JSON)

We parse URLs properly first so reversed query strings like
  watch?list=PL...&v=VIDEO_ID
are handled, then fall back to regex. The regex also matches JSON
renderer keys (videoRenderer, gridVideoRenderer, compactVideoRenderer,
playlistVideoRenderer) and the bare "videoId" field.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

VIDEO_ID_RE = re.compile(
    r"""(?:youtube(?:-nocookie)?\.com/    # full youtube url
           (?:watch\?(?:[^#\s]*&)?v=
           |embed/
           |shorts/
           |live/
           )
       |youtu\.be/                            # youtu.be short url
       |(?:^|[\s\"'<>])watch\?(?:[^#\s&]*&)*v=  # bare watch?...v= (no host)
       )
       ([A-Za-z0-9_-]{11})""",
    re.VERBOSE,
)

JSON_VIDEOID_RE = re.compile(
    r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"'
)

VALID_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def is_valid_video_id(vid: str | None) -> bool:
    return bool(vid) and bool(VALID_ID_RE.match(vid or ""))


def _from_url(text_url: str) -> list[str]:
    """Extract IDs from a single URL via query parsing + regex fallback."""
    ids: list[str] = []
    try:
        parts = urlsplit(text_url)
    except ValueError:
        return ids
    if parts.netloc and "youtu.be" in parts.netloc:
        seg = parts.path.strip("/").split("/")[0]
        if is_valid_video_id(seg):
            ids.append(seg)
        return ids
    if parts.netloc and "youtube" in parts.netloc:
        if parts.path.startswith("/watch"):
            qs = parse_qs(parts.query)
            v = qs.get("v", [None])[0]
            if is_valid_video_id(v):
                ids.append(v)
        elif parts.path.startswith(("/embed/", "/shorts/", "/live/")):
            seg = parts.path.rstrip("/").rpartition("/")[2]
            if is_valid_video_id(seg):
                ids.append(seg)
    return ids


def extract_video_ids(text: str) -> list[str]:
    """Return ordered, deduplicated video IDs found in `text`.

    The text may be a description, an archived HTML blob or any mixed
    string. URLs are parsed first; regex catches anything URL parsing
    misses (including JSON keys). Order of first appearance is preserved.
    """
    if not text:
        return []
    seen: set[str] = set()
    out: list[str] = []

    # 1. URL-based extraction handles the common well-formed links and
    #    tolerates reordered query parameters.
    for token in re.findall(r"https?://[^\s\"'<>]+", text):
        for vid in _from_url(token):
            if vid not in seen:
                seen.add(vid)
                out.append(vid)

    # 2. Regex catches watch?v=/embed/shorts/live/youtu.be in non-URL
    #    positions and in noisy archived HTML.
    for m in VIDEO_ID_RE.finditer(text):
        vid = m.group(1)
        if vid not in seen:
            seen.add(vid)
            out.append(vid)

    # 3. JSON renderer keys ("videoId": "...").
    for m in JSON_VIDEOID_RE.finditer(text):
        vid = m.group(1)
        if vid not in seen:
            seen.add(vid)
            out.append(vid)

    return out