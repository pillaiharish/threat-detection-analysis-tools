"""Playlists source (Stage A).

Enumerate the channel's public /playlists tab flat; then enumerate every
playlist's item IDs flat. Each candidate video is returned together with
the Evidence row that explains where it was found (which playlist).

  candidate_video_ids  = union of all playlist item IDs (deduped)
  evidence pairs        = list of (video_id, Evidence)

Flat extraction can omit fields; availability being None means UNKNOWN,
never public. We do not classify status here; Stage B validation does.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from models import ChannelIdentity, Evidence


def _flat_opts(socket_timeout: int) -> dict[str, Any]:
    return {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "flat": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": socket_timeout,
    }


def enumerate_playlists(
    channel: ChannelIdentity, socket_timeout: int, token,
) -> list[dict[str, Any]]:
    import yt_dlp
    token.raise_if_cancelled()
    with yt_dlp.YoutubeDL(_flat_opts(socket_timeout)) as ydl:
        info = ydl.extract_info(channel.playlists_url, download=False) or {}
    out: list[dict[str, Any]] = []
    for e in info.get("entries") or []:
        pid = e.get("id")
        if not pid:
            continue
        out.append({
            "playlist_id": pid,
            "title": e.get("title"),
            "url": e.get("url")
            or f"https://www.youtube.com/playlist?list={pid}",
        })
    return out


def collect_playlist_candidates(
    channel: ChannelIdentity,
    playlists: list[dict[str, Any]],
    max_items_per_playlist: int,
    max_total_candidates: int,
    socket_timeout: int,
    token,
) -> tuple[set[str], list[tuple[str, Evidence]], list[str]]:
    """Return (candidate_ids, (vid, Evidence) pairs, partial_reasons)."""
    import yt_dlp
    from videoid import is_valid_video_id

    candidates: set[str] = set()
    pairs: list[tuple[str, Evidence]] = []
    partials: list[str] = []
    now = datetime.now(UTC)

    for pl in playlists:
        token.raise_if_cancelled()
        if len(candidates) >= max_total_candidates:
            partials.append(
                f"Candidate collection stopped after max_total_candidates={max_total_candidates}"
            )
            break
        try:
            with yt_dlp.YoutubeDL(_flat_opts(socket_timeout)) as ydl:
                pinfo = ydl.extract_info(pl["url"], download=False) or {}
        except Exception:
            partials.append(f"Playlist {pl.get('playlist_id')} extraction failed")
            continue

        count = 0
        for item in pinfo.get("entries") or []:
            vid = item.get("id")
            if not is_valid_video_id(vid):
                continue
            count += 1
            if count > max_items_per_playlist:
                partials.append(
                    f"Playlist {pl.get('playlist_id')} stopped after "
                    f"{max_items_per_playlist} items"
                )
                break
            if len(candidates) >= max_total_candidates:
                partials.append(
                    f"Candidate collection stopped after max_total_candidates={max_total_candidates}"
                )
                break
            candidates.add(vid)
            pairs.append((
                vid,
                Evidence(
                    type="public_playlist",
                    # The source of exposure is the PLAYLIST the unlisted
                    # video was found in — not the video's own watch URL
                    # (the video id is the *subject* of the evidence, not
                    # its source).
                    source_url=f"https://www.youtube.com/playlist?list={pl['playlist_id']}",
                    observed_at=now,
                    extraction_pattern="playlist_item",
                    playlist_id=pl["playlist_id"],
                    playlist_title=pl.get("title"),
                ),
            ))
    return candidates, pairs, partials