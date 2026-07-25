"""Wayback Machine source (two-stage, extract-only).

Stage 1: CDX discovery; Stage 2: fetch archived HTML and extract candidate
video IDs. We never render archived HTML. Wayback references are historical
only — they do not prove unlisted status or ownership.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from models import ChannelIdentity, Evidence
from videoid import extract_video_ids, is_valid_video_id

CDX_URL = "https://web.archive.org/cdx/search/cdx"
ARCHIVE_TEMPLATE = "https://web.archive.org/web/{timestamp}/{original}"
USER_AGENT = "ytdl-unlisted/0.1 (local research)"


def _url_patterns(channel: ChannelIdentity) -> list[str]:
    patterns = [
        f"www.youtube.com/channel/{channel.channel_id}/*",
        f"www.youtube.com/channel/{channel.channel_id}",
    ]
    if channel.handle:
        patterns.append(f"www.youtube.com/{channel.handle}/*")
        patterns.append(f"www.youtube.com/{channel.handle}")
    return patterns


def query_cdx(
    url_pattern: str, max_captures: int, timeout: int, token, client: httpx.Client,
) -> list[dict[str, str]]:
    params = {
        "url": url_pattern,
        "output": "json",
        "fl": "timestamp,original,statuscode,mimetype,digest",
        "filter": ["statuscode:200", "mimetype:text/html"],
        "collapse": "digest",
        "limit": str(max_captures),
    }
    token.raise_if_cancelled()
    r = client.get(CDX_URL, params=params)
    r.raise_for_status()
    rows = r.json()
    if not rows or len(rows) < 2:
        return []
    header, body = rows[0], rows[1:]
    idx = {name: i for i, name in enumerate(header)}
    out = []
    for raw in body:
        if token.check():
            raise __import__("errors").ScanCancelledError()
        out.append({
            "timestamp": raw[idx["timestamp"]],
            "original": raw[idx["original"]],
            "digest": raw[idx["digest"]],
        })
    return out


def fetch_and_extract(
    row: dict[str, str], timeout: int, token, client: httpx.Client,
) -> tuple[str, list[str]]:
    archive_url = ARCHIVE_TEMPLATE.format(
        timestamp=row["timestamp"], original=row["original"],
    )
    token.raise_if_cancelled()
    try:
        r = client.get(archive_url)
        if r.status_code != 200:
            return archive_url, []
        return archive_url, extract_video_ids(r.text)
    except Exception:
        return archive_url, []


def collect_wayback_candidates(
    channel: ChannelIdentity,
    existing_candidates: set[str],
    max_captures: int,
    timeout: int,
    token,
) -> tuple[set[str], list[tuple[str, Evidence]], list[str]]:
    new_candidates: set[str] = set()
    pairs: list[tuple[str, Evidence]] = []
    partials: list[str] = []
    now = datetime.now(UTC)
    # Dedup by (video_id, archive_url): a single archived page that mentions
    # the same id via both watch?v= and "videoId":"..." yields ONE evidence row.
    seen_pairs: set[tuple[str, str]] = set()

    with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
        for pattern in _url_patterns(channel):
            token.raise_if_cancelled()
            try:
                rows = query_cdx(pattern, max_captures, timeout, token, client)
            except Exception as exc:
                partials.append(f"CDX query failed for {pattern}: {type(exc).__name__}")
                continue
            for row in rows:
                token.raise_if_cancelled()
                archive_url, ids = fetch_and_extract(row, timeout, token, client)
                # Dedup ids within this archived page too.
                page_ids = list(dict.fromkeys(ids))
                for vid in page_ids:
                    if vid in existing_candidates or not is_valid_video_id(vid):
                        continue
                    key = (vid, archive_url)
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    new_candidates.add(vid)
                    pairs.append((
                        vid,
                        Evidence(
                            type="wayback_page_reference",
                            source_url=archive_url,
                            observed_at=now,
                            archive_timestamp=row["timestamp"],
                            # Truthful generic label: we extract IDs from
                            # archived HTML via multiple patterns (videoId,
                            # watch?v=, embed/, etc.) rather than one. The
                            # video id is the subject; the archive URL is
                            # the source.
                            extraction_pattern="archived_html_reference",
                        ),
                    ))
    return new_candidates, pairs, partials