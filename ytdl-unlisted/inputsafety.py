"""Strict channel-input parser.

Only supported inputs reach yt-dlp. Arbitrary URLs are rejected so the
scanner cannot be turned into a general URL fetcher.

Supported:
  @handle
  UCxxxxxxxxxxxxxxxxxxxxxx        (24-char channel id, UC + 22)
  youtube.com/@handle[/<tab>]
  www.youtube.com/@handle[/<tab>]
  m.youtube.com/@handle[/<tab>]
  youtube.com/channel/UC...
  youtube.com/user/legacy-name
  youtube.com/c/custom-name

`youtu.be` is intentionally NOT accepted: a youtu.be URL identifies a
video, never a channel.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from errors import InvalidChannelInputError

CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
HANDLE_RE = re.compile(r"^@[A-Za-z0-9._-]+$")
LEGACY_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")

_ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
}

_ALLOWED_PATH_PREFIXES = (
    "/@",          # handle, possibly with /videos, /shorts, etc.
    "/channel/",   # UC channel id
    "/user/",      # legacy username
    "/c/",         # legacy custom name
)

_ALLOWED_TAB_SUFFIXES = (
    "/videos", "/shorts", "/streams", "/playlists",
    "/featured", "/community",
)


class ParsedChannelInput:
    """A normalised, validated channel reference.

    Exactly one of: handle, channel_id, legacy_user, custom_name is set.
    The original_path retains the tab (if present) so callers know whether
    the user pointed at a specific tab.
    """

    def __init__(
        self,
        *,
        handle: str | None = None,
        channel_id: str | None = None,
        legacy_user: str | None = None,
        custom_name: str | None = None,
        original: str = "",
        original_path: str = "",
        is_video_link: bool = False,
        video_id: str | None = None,
    ) -> None:
        self.handle = handle
        self.channel_id = channel_id
        self.legacy_user = legacy_user
        self.custom_name = custom_name
        self.original = original
        self.original_path = original_path
        self.is_video_link = is_video_link
        self.video_id = video_id

    def __repr__(self) -> str:
        kind = "handle" if self.handle else (
            "channel_id" if self.channel_id else (
                "legacy_user" if self.legacy_user else "custom_name"
            )
        )
        val = self.handle or self.channel_id or self.legacy_user or self.custom_name
        return f"ParsedChannelInput({kind}={val!r}, tab={self.tab_suffix()!r})"

    def tab_suffix(self) -> str | None:
        """Return e.g. '/videos' if the input pointed at a specific tab."""
        if not self.original_path:
            return None
        for suf in _ALLOWED_TAB_SUFFIXES:
            if self.original_path.endswith(suf):
                return suf
        return None

    def primary_url(self) -> str:
        """Canonical channel home URL for resolution (no tab)."""
        base = "https://www.youtube.com/"
        if self.handle:
            return base + self.handle
        if self.channel_id:
            return base + "channel/" + self.channel_id
        if self.legacy_user:
            return base + "user/" + self.legacy_user
        if self.custom_name:
            return base + "c/" + self.custom_name
        raise ValueError("empty ParsedChannelInput")


def parse_channel_input(raw: str) -> ParsedChannelInput:
    """Validate and normalise a channel input. Raises on unsupported input."""
    if not raw:
        raise InvalidChannelInputError("empty input")
    s = raw.strip()
    if not s:
        raise InvalidChannelInputError("empty input")

    # Bare @handle.
    if s.startswith("@"):
        if not HANDLE_RE.match(s):
            raise InvalidChannelInputError(f"invalid handle: {s!r}")
        return ParsedChannelInput(handle=s, original=s, original_path="")

    # Bare UC channel id (no scheme/host).
    if "/" not in s and CHANNEL_ID_RE.match(s):
        return ParsedChannelInput(channel_id=s, original=s, original_path="")

    # Anything that looks like a URL. Reject anything without a scheme so
    # we do not accidentally treat plain text as a host.
    has_scheme = "://" in s
    if not has_scheme:
        # Could be "youtube.com/@foo" — add a scheme for urlsplit.
        if s.startswith("youtube.com") or s.startswith("www.") or s.startswith("m."):
            s = "https://" + s
            has_scheme = True
    if not has_scheme:
        raise InvalidChannelInputError(
            "input is not a @handle, a UC channel id, or a youtube.com URL"
        )

    parts = urlsplit(s)
    host = parts.netloc.lower()
    if not host or host not in _ALLOWED_HOSTS:
        raise InvalidChannelInputError(f"unsupported host: {host!r}")

    if host == "youtu.be":
        raise InvalidChannelInputError(
            "youtu.be identifies a video, not a channel; "
            "supply a @handle or UC channel id instead"
        )

    path = parts.path or ""
    if not path or not path.startswith("/"):
        raise InvalidChannelInputError("missing channel path in URL")

    # Reject unsupported prefixes outright.
    if not path.startswith(_ALLOWED_PATH_PREFIXES):
        raise InvalidChannelInputError(f"unsupported channel URL path: {path!r}")

    # Strip a trailing slash for comparison.
    norm = path[:-1] if path != "/" and path.endswith("/") else path

    # /@handle[/tab]
    if norm.startswith("/@"):
        handle, _, suffix = norm[1:].partition("/")
        if not HANDLE_RE.match(handle):
            raise InvalidChannelInputError(f"invalid handle in URL: {handle!r}")
        return ParsedChannelInput(
            handle=handle, original=raw, original_path=norm,
        )

    # /channel/UC...
    if norm.startswith("/channel/"):
        cid = norm[len("/channel/"):]
        # Strip an optional /videos etc.
        cid, _, suffix = cid.partition("/")
        if not CHANNEL_ID_RE.match(cid):
            raise InvalidChannelInputError(f"invalid channel id in URL: {cid!r}")
        return ParsedChannelInput(
            channel_id=cid, original=raw, original_path=norm,
        )

    # /user/legacy-name
    if norm.startswith("/user/"):
        name = norm[len("/user/"):]
        name, _, suffix = name.partition("/")
        if not LEGACY_USER_RE.match(name):
            raise InvalidChannelInputError(f"invalid legacy username: {name!r}")
        return ParsedChannelInput(
            legacy_user=name, original=raw, original_path=norm,
        )

    # /c/custom-name
    if norm.startswith("/c/"):
        name = norm[len("/c/"):]
        name, _, suffix = name.partition("/")
        if not LEGACY_USER_RE.match(name):
            raise InvalidChannelInputError(f"invalid custom name: {name!r}")
        return ParsedChannelInput(
            custom_name=name, original=raw, original_path=norm,
        )

    raise InvalidChannelInputError(f"unsupported channel URL: {raw!r}")