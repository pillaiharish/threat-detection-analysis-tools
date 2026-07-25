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
    source_page_ids,  # list[(video_id, upload_date|None)] OR set[str]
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

    source_page_ids is a list[(video_id, upload_date|None)] preserving
    yt-dlp tab order; when upload_date is present we sort newest-first
    by real upload date (NOT by video id, which is not chronological).
    When no upload dates are available we keep the preserved tab order.
    For backward-compat a plain set[str] is accepted (falls back to
    insertion order, which for a set is arbitrary — callers should pass
    the ordered list from uploads.enumerate_public_upload_ids).
    """
    import yt_dlp

    # Normalise: support both the new ordered list form and the legacy set.
    if isinstance(source_page_ids, dict) or hasattr(source_page_ids, "add"):
        # Legacy set[str]: no dates available; use arbitrary order.
        ordered = [(vid, None) for vid in source_page_ids]
    else:
        ordered = list(source_page_ids)

    # If upload dates are present, sort newest-first/oldest-first by real
    # date (YYYYMMDD sorts lexically). If any date is missing, fall back to
    # preserved tab order so we don't shuffle undated entries by video id.
    have_dates = all(d is not None for _, d in ordered) and bool(ordered)
    if have_dates:
        ordered.sort(key=lambda iv: iv[1] or "", reverse=newest_first)
    elif newest_first:
        # No reliable dates: keep tab order. /videos is typically already
        # newest-first; do NOT reverse by video id (would be wrong).
        pass

    ids = [vid for vid, _ in ordered]
    # Set of source-page video ids for the "don't re-add own uploads" check.
    # (source_page_ids may now be a list[(vid, date)] rather than a set[str].)
    if isinstance(source_page_ids, dict) or hasattr(source_page_ids, "add"):
        source_id_set = set(source_page_ids)
    else:
        source_id_set = {vid for vid, _ in source_page_ids}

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
            if cid in existing_candidates or cid in source_id_set:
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