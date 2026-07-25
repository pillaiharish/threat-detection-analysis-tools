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


_YTDLP_HINTS: tuple[tuple[str, ErrorCode], ...] = (
    ("Private video", ErrorCode.PRIVATE),
    ("This video is private", ErrorCode.PRIVATE),
    ("Login required", ErrorCode.LOGIN_REQUIRED),
    ("Sign in to confirm", ErrorCode.LOGIN_REQUIRED),
    ("age", ErrorCode.AGE_RESTRICTED),
    ("Age-restricted", ErrorCode.AGE_RESTRICTED),
    ("not available in your country", ErrorCode.GEO_BLOCKED),
    ("Video unavailable", ErrorCode.NOT_FOUND),
    ("This video is not available", ErrorCode.NOT_FOUND),
    ("members-only", ErrorCode.MEMBERS_ONLY),
    ("Members-only", ErrorCode.MEMBERS_ONLY),
    ("bot", ErrorCode.BOT_CHALLENGE),
    ("too many requests", ErrorCode.RATE_LIMITED),
    ("429", ErrorCode.RATE_LIMITED),
    ("HTTP Error 404", ErrorCode.NOT_FOUND),
    ("Video not found", ErrorCode.NOT_FOUND),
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