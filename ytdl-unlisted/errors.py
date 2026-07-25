"""Application error types and yt-dlp exception classification."""

from __future__ import annotations

from typing import Any

from enums import ErrorCode


class ScannerError(Exception):
    """Base error for the scanner."""


class InvalidChannelInputError(ScannerError):
    """The supplied input is not a supported YouTube channel identifier."""


class ScanCancelledError(ScannerError):
    """Raised cooperatively when a scan's cancellation token is set."""


class ScanConflictError(ScannerError):
    """Raised when a scan is attempted while another is already running."""


class ChannelResolutionError(ScannerError):
    """A channel could not be resolved to a canonical identity."""


# yt-dlp error-text -> ErrorCode hints. Ordered specific-first so a more
# precise match wins over a looser one. All comparisons are lowercase
# substring containment. We deliberately AVOID bare tokens like "age",
# "bot", "429" that match unrelated words ("webpage", "bot" in URLs, etc.).
_YTDLP_HINTS: tuple[tuple[str, ErrorCode], ...] = (
    # Bot challenge / PO-token sign-in wall — most specific.
    ("sign in to confirm you're not a bot", ErrorCode.BOT_CHALLENGE),
    ("sign in to confirm", ErrorCode.BOT_CHALLENGE),
    # Membership.
    ("members-only", ErrorCode.MEMBERS_ONLY),
    # Age restriction — use the specific phrases, never the bare "age".
    ("age-restricted", ErrorCode.AGE_RESTRICTED),
    ("confirm your age", ErrorCode.AGE_RESTRICTED),
    # Privacy / login.
    ("private video", ErrorCode.PRIVATE),
    ("this video is private", ErrorCode.PRIVATE),
    ("login required", ErrorCode.LOGIN_REQUIRED),
    ("sign in if you've been given access", ErrorCode.PRIVATE),
    # Geo.
    ("not available in your country", ErrorCode.GEO_BLOCKED),
    # Not found / unavailable (keep the specific phrase).
    ("video unavailable", ErrorCode.NOT_FOUND),
    ("this video is not available", ErrorCode.NOT_FOUND),
    # Rate limiting — use the specific HTTP status text, not bare "429".
    ("http error 429", ErrorCode.RATE_LIMITED),
    ("too many requests", ErrorCode.RATE_LIMITED),
    ("http error 404", ErrorCode.NOT_FOUND),
    ("video not found", ErrorCode.NOT_FOUND),
)


def classify_extraction_failure(exc: BaseException, video_id: str) -> tuple[ErrorCode, str]:
    """Map a yt-dlp exception to a stable ErrorCode plus a human message."""
    msg = str(exc) or exc.__class__.__name__
    lowered = msg.lower()
    for hint, code in _YTDLP_HINTS:
        if hint.lower() in lowered:
            return code, f"{video_id}: {msg}"
    if "timeout" in lowered or "timed out" in lowered:
        return ErrorCode.NETWORK_FAILURE, f"{video_id}: network timeout"
    if "connection" in lowered or "socket" in lowered:
        return ErrorCode.NETWORK_FAILURE, f"{video_id}: network failure"
    return ErrorCode.EXTRACTOR_FAILURE, f"{video_id}: {msg}"


def safe_metadata(info: dict[str, Any] | None) -> dict[str, Any]:
    """Reduce a yt-dlp info dict to the small set of fields we rely on.

    yt-dlp's extract_info output can be large and nested. We deliberately
    copy only the scalar fields we inspect so that nothing unexpected is
    serialised into storage.
    """
    if not isinstance(info, dict):
        return {}
    keys = (
        "id", "title", "channel_id", "channel", "availability",
        "is_private", "live_status", "view_count",
    )
    return {k: info.get(k) for k in keys if k in info}