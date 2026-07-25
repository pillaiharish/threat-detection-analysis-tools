"""Descriptions source.

Source-page IDs (public uploads) are full-extracted individually so that
their descriptions become available. YouTube links in descriptions
become candidate IDs; only IDs not already known enter the candidate
pool. The public uploads themselves are NOT candidates.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import ChannelIdentity, Evidence
from videoid import extract_video_ids, is_valid_video_id


def _full_opts(socket_timeout: int, retries: int) -> dict[str, Any]:
    return {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": socket_timeout,
        "retries": retries,
        "ignoreerrors": True,
        "writeinfojson": False,
    }


def collect_description_candidates(
    source_page_ids: set[str],
    existing_candidates: set[str],
    max_description_videos: int,
    newest_first: bool,
    socket_timeout: int,
    retries: int,
    token,
) -> tuple[set[str], list[tuple[str, Evidence]], list[str]]:
    """Full-extract up to N uploads, mine descriptions for new candidates.

    The channel's own public uploads (`source_page_ids`) are NOT candidates
    even if cross-linked from another description — they are already
    public uploads of the target channel and validating them again would
    be wasteful. Only genuinely new IDs enter the candidate pool.
    """
    import yt_dlp

    ids = sorted(source_page_ids, reverse=newest_first)
    if len(ids) > max_description_videos:
        ids = ids[:max_description_videos]
    partials: list[str] = []
    new_candidates: set[str] = set()
    pairs: list[tuple[str, Evidence]] = []
    now = datetime.now(UTC)

    for vid in ids:
        token.raise_if_cancelled()
        url = f"https://www.youtube.com/watch?v={vid}"
        try:
            with yt_dlp.YoutubeDL(_full_opts(socket_timeout, retries)) as ydl:
                info = ydl.extract_info(url, download=False) or {}
        except Exception:
            partials.append(f"description extraction failed for {vid}")
            continue

        desc = info.get("description") or ""
        for cid in extract_video_ids(desc):
            if cid == vid or not is_valid_video_id(cid):
                continue
            if cid in existing_candidates or cid in source_page_ids:
                continue
            new_candidates.add(cid)
            pairs.append((
                cid,
                Evidence(
                    type="description_link",
                    source_url=url,
                    observed_at=now,
                    extraction_pattern="description",
                ),
            ))
    return new_candidates, pairs, partials