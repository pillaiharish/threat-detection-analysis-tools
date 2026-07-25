"""Stage B: full candidate validation.

Fully extracts a single video via a per-worker yt-dlp instance and
returns a unified ValidationResult derived from either returned
metadata or a raised exception.

Each call to validate_video() creates its own YoutubeDL object, because
YoutubeDL is not safe to share across threads.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from enums import Confidence, CurrentStatus, ErrorCode, Ownership
from errors import ScanCancelledError, classify_extraction_failure, safe_metadata
from models import ValidationResult


def _ytdlp_options(socket_timeout: int, retries: int, extractor_retries: int) -> dict[str, Any]:
    return {
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": socket_timeout,
        "retries": retries,
        "extractor_retries": extractor_retries,
        "fragment_retries": 0,
        # NOTE: ignoreerrors=False for Stage B validation. With True, a
        # private/login-required/etc. video can silently return None and be
        # classified as a generic not_found rather than its real ErrorCode.
        # Stage A flat collection keeps ignoreerrors=True so a single bad
        # playlist entry doesn't abort the whole enumeration.
        "ignoreerrors": False,
    }


_AVAILABILITY_TO_STATUS: dict[str, CurrentStatus] = {
    "public": CurrentStatus.PUBLIC,
    "unlisted": CurrentStatus.UNLISTED,
    "private": CurrentStatus.PRIVATE,
    # yt-dlp uses membership-related tokens for members-only content.
    "premium_only": CurrentStatus.MEMBERS_ONLY,
    "subscriber_only": CurrentStatus.MEMBERS_ONLY,
    "needs_auth": CurrentStatus.UNAVAILABLE,
}


def _status_from_info(info: dict[str, Any]) -> CurrentStatus:
    """Map a yt-dlp info dict to a CurrentStatus, treating None as unknown."""
    if not info:
        return CurrentStatus.UNAVAILABLE
    if info.get("is_private"):
        return CurrentStatus.PRIVATE
    avail = info.get("availability")
    if avail is None:
        # A present entry with no availability may be an age-restricted or
        # otherwise limited item; we must not assume public.
        return CurrentStatus.UNKNOWN
    return _AVAILABILITY_TO_STATUS.get(str(avail).lower(), CurrentStatus.UNKNOWN)


def _ownership_from_info(
    info: dict[str, Any], target_channel_id: str | None
) -> tuple[Ownership, str | None]:
    owner = info.get("channel_id")
    if owner is None or target_channel_id is None:
        return Ownership.UNKNOWN, owner
    if owner == target_channel_id:
        return Ownership.MATCHED, owner
    return Ownership.DIFFERENT_OWNER, owner


def validate_video_id(
    video_id: str,
    target_channel_id: str | None,
    socket_timeout: int,
    retries: int,
    extractor_retries: int,
) -> ValidationResult:
    """Fully validate one video id with its own YoutubeDL instance."""
    import yt_dlp  # imported lazily so tests can mock or skip it

    url = f"https://www.youtube.com/watch?v={video_id}"
    opts = _ytdlp_options(socket_timeout, retries, extractor_retries)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            raw = ydl.extract_info(url, download=False)
    except ScanCancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - classify all yt-dlp failures
        code, msg = classify_extraction_failure(exc, video_id)
        return ValidationResult(
            video_id=video_id,
            current_status=CurrentStatus.UNAVAILABLE,
            ownership=Ownership.UNKNOWN,
            owner_channel_id=None,
            title=None,
            error_code=code,
            error_message=msg,
        )

    info = safe_metadata(raw)
    if not info:
        return ValidationResult(
            video_id=video_id,
            current_status=CurrentStatus.UNAVAILABLE,
            ownership=Ownership.UNKNOWN,
            owner_channel_id=None,
            title=None,
            error_code=ErrorCode.NOT_FOUND,
            error_message=f"{video_id}: extract_info returned no metadata",
        )

    status = _status_from_info(info)
    ownership, owner_id = _ownership_from_info(info, target_channel_id)
    return ValidationResult(
        video_id=video_id,
        current_status=status,
        ownership=ownership,
        owner_channel_id=owner_id,
        title=info.get("title"),
        error_code=None,
        error_message=None,
    )


def derive_confidence(
    result: ValidationResult,
    evidence_types: set[str] | None = None,
) -> Confidence:
    """Evidence-aware confidence per the approved model.

    - unlisted + matched                       -> CONFIRMED
    - wayback-only evidence, and current
      metadata cannot be verified (error or
      UNKNOWN/UNAVAILABLE status)             -> HISTORICAL_ONLY
    - matched + UNKNOWN status, with
      non-wayback evidence                     -> PROBABLE
    - everything else (incl. verified
      public + matched)                        -> UNRESOLVED

    Per the reviewer: a verified PUBLIC video is not the scanner's target
    (we care about unlisted), so the pessimistic UNRESOLVED label is
    acceptable and matches the spec text literally.
    """
    ev = evidence_types or set()
    only_wayback = ev == {"wayback_page_reference"}

    if (
        result.current_status == CurrentStatus.UNLISTED
        and result.ownership == Ownership.MATCHED
    ):
        return Confidence.CONFIRMED

    if only_wayback and (
        result.error_code is not None
        or result.current_status in {
            CurrentStatus.UNKNOWN,
            CurrentStatus.UNAVAILABLE,
        }
    ):
        return Confidence.HISTORICAL_ONLY

    if (
        result.ownership == Ownership.MATCHED
        and result.current_status == CurrentStatus.UNKNOWN
        and not only_wayback
    ):
        return Confidence.PROBABLE

    return Confidence.UNRESOLVED


def finding_from_result(
    res: ValidationResult,
    refreshed_at: datetime | None = None,
    evidence_types: set[str] | None = None,
) -> tuple[CurrentStatus, Ownership, Confidence, datetime]:
    """Derive confidence via derive_confidence. Caller stores evidence."""
    when = refreshed_at or datetime.now(UTC)
    confidence = derive_confidence(res, evidence_types)
    return res.current_status, res.ownership, confidence, when