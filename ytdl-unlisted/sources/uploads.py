"""Uploads source: public upload IDs across /videos, /shorts, /streams.

These IDs are **source_page_ids** — their descriptions are inspected;
they are NOT validation candidates themselves (they are the channel's
own public uploads).

Per the approved correction, the same upload can appear under multiple
tabs, so source_page_ids is unioned across tabs.

Order preservation:
  yt-dlp flat extraction returns tab entries in the channel's display
  order (typically newest-first for /videos). We must NOT collapse to
  a set, because DESCRIPTION_SCAN_NEWEST_FIRST previously sorted the
  set *alphabetically by video id* — and YouTube video IDs do not
  encode upload chronology. We return an ordered, deduplicated list of
  (video_id, upload_date|None) preserving first-seen order across tabs,
  carrying upload_date when yt-dlp provides it so the description
  scanner can sort newest-first by real upload date.
"""

from __future__ import annotations

from typing import Any

from errors import ScanCancelledError
from models import ChannelIdentity
from videoid import is_valid_video_id


def _flat_opts(socket_timeout: int) -> dict[str, Any]:
    return {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": socket_timeout,
    }


def enumerate_public_upload_ids(
    channel: ChannelIdentity,
    socket_timeout: int,
    token,
) -> tuple[list[tuple[str, str | None]], list[str]]:
    """Return deduped public uploads as [(video_id, upload_date|None)].

    Order: yt-dlp tab order (videos -> shorts -> streams), deduplicated by
    first occurrence across tabs. upload_date is the flat entry's
    'upload_date' field (YYYYMMDD) when present, else None.
    """
    import yt_dlp

    ordered: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    partials: list[str] = []

    for tab, url in (
        ("videos", channel.videos_url),
        ("shorts", channel.shorts_url),
        ("streams", channel.streams_url),
    ):
        if hasattr(token, "raise_if_cancelled"):
            token.raise_if_cancelled()
        try:
            with yt_dlp.YoutubeDL(_flat_opts(socket_timeout)) as ydl:
                info = ydl.extract_info(url, download=False) or {}
        except ScanCancelledError:
            raise
        except Exception:
            partials.append(f"{tab} tab extraction failed")
            continue

        for item in info.get("entries") or []:
            vid = item.get("id")
            if not is_valid_video_id(vid) or vid in seen:
                continue
            seen.add(vid)
            # yt-dlp flat entries may carry upload_date as YYYYMMDD.
            upload_date = item.get("upload_date")
            ordered.append((vid, upload_date))

    return ordered, partials