"""Channel identity resolution.

We use yt-dlp flat extraction against the channel home URL to learn the
canonical channel id, title and handle. We do NOT rely on yt-dlp to
auto-select every tab; the calling code fetches /videos, /shorts,
/streams and /playlists explicitly.
"""

from __future__ import annotations

from typing import Any

from inputsafety import ParsedChannelInput, parse_channel_input
from models import ChannelIdentity
from errors import ChannelResolutionError


def _ytdlp_flat_options(socket_timeout: int) -> dict[str, Any]:
    return {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": socket_timeout,
    }


def _build_urls(channel_id: str, handle: str | None) -> tuple[str, str, str, str, str]:
    base = "https://www.youtube.com/channel/" + channel_id
    canonical = base
    videos = base + "/videos"
    shorts = base + "/shorts"
    streams = base + "/streams"
    playlists = base + "/playlists"
    return canonical, videos, shorts, streams, playlists


def resolve_channel(
    parsed: ParsedChannelInput,
    socket_timeout: int,
) -> ChannelIdentity:
    """Resolve a parsed input to a ChannelIdentity via yt-dlp flat extract.

    If the user already supplied a UC channel id we trust it; otherwise
    we flat-extract the supplied URL and read channel_id from the result.
    """
    import yt_dlp  # lazy import

    if parsed.channel_id:
        canonical, videos, shorts, streams, playlists = _build_urls(
            parsed.channel_id, parsed.handle
        )
        # Fetch the title if cheap; otherwise leave None. We do one flat
        # call to the canonical channel home to pick up title/handle.
        title: str | None = None
        handle: str | None = parsed.handle
        try:
            with yt_dlp.YoutubeDL(_ytdlp_flat_options(socket_timeout)) as ydl:
                info = ydl.extract_info(canonical, download=False) or {}
                title = info.get("channel") or info.get("title")
                if not handle:
                    handle = _extract_handle(info)
        except Exception as exc:  # noqa: BLE001
            raise ChannelResolutionError(
                f"could not resolve channel id {parsed.channel_id}: {exc}"
            ) from exc
        return ChannelIdentity(
            channel_id=parsed.channel_id, handle=handle, title=title,
            canonical_url=canonical, videos_url=videos,
            shorts_url=shorts, streams_url=streams, playlists_url=playlists,
        )

    # handle / legacy_user / custom_name -> resolve via flat extract of URL
    url = parsed.primary_url()
    try:
        with yt_dlp.YoutubeDL(_ytdlp_flat_options(socket_timeout)) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as exc:  # noqa: BLE001
        raise ChannelResolutionError(f"could not resolve {url}: {exc}") from exc

    channel_id = info.get("channel_id") or info.get("uploader_id")
    if not channel_id or not channel_id.startswith("UC"):
        raise ChannelResolutionError(
            f"flat extract of {url} did not yield a UC channel id"
        )

    title = info.get("channel") or info.get("title")
    handle = parsed.handle or _extract_handle(info)
    canonical, videos, shorts, streams, playlists = _build_urls(channel_id, handle)
    return ChannelIdentity(
        channel_id=channel_id, handle=handle, title=title,
        canonical_url=canonical, videos_url=videos,
        shorts_url=shorts, streams_url=streams, playlists_url=playlists,
    )


def _extract_handle(info: dict[str, Any]) -> str | None:
    """Best-effort handle extraction from a yt-dlp channel info dict.

    Returns '@name' (no leading slash) so callers can build URLs as
    f'www.youtube.com/{handle}' without producing a double slash.
    """
    url = info.get("uploader_url") or info.get("channel_url") or ""
    if "/@" in url:
        seg = url.split("/@", 1)[1]
        return "@" + seg.rstrip("/").split("/")[0]
    return None