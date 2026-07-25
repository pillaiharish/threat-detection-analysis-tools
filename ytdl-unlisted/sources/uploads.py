"""Uploads source: public upload IDs across /videos, /shorts, /streams.

These IDs are **source_page_ids** — their descriptions are inspected;
they are NOT validation candidates themselves (they are the channel's
own public uploads).

Per the approved correction, the same upload can appear under multiple
tabs, so source_page_ids is unioned across tabs.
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
) -> tuple[set[str], list[str]]:
    """Return deduped public upload IDs across videos/shorts/streams tabs."""
    import yt_dlp

    source_page_ids: set[str] = set()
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
            if is_valid_video_id(vid) and vid not in source_page_ids:
                source_page_ids.add(vid)

    return source_page_ids, partials