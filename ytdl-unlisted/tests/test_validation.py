from datetime import UTC, datetime

import pytest

from enums import Confidence, CurrentStatus, ErrorCode, Ownership
from errors import ScanCancelledError
from models import Evidence, ValidationResult
from validation import finding_from_result


def _res(status, ownership, vid="OIuG1bBkfs0"):
    return ValidationResult(
        video_id=vid, current_status=status, ownership=ownership,
        owner_channel_id="UC123" if ownership == Ownership.MATCHED else None,
        title="t", error_code=None, error_message=None,
    )


def test_confirmed_unlisted_and_matched():
    res = _res(CurrentStatus.UNLISTED, Ownership.MATCHED)
    status, owner, conf, _ = finding_from_result(res)
    assert (status, owner, conf) == (
        CurrentStatus.UNLISTED, Ownership.MATCHED, Confidence.CONFIRMED
    )


def test_verified_public_matched_is_unresolved():
    """Verified public + matched falls through to UNRESOLVED per the
    approved spec: 'probable' is reserved for strong-evidence with
    unverifiable status, and the scanner's target is unlisted videos,
    not verified public ones."""
    res = _res(CurrentStatus.PUBLIC, Ownership.MATCHED)
    _, _, conf, _ = finding_from_result(res, evidence_types={"public_playlist"})
    assert conf == Confidence.UNRESOLVED


def test_unresolved_unknown_status():
    res = _res(CurrentStatus.UNKNOWN, Ownership.UNKNOWN)
    _, _, conf, _ = finding_from_result(res)
    assert conf == Confidence.UNRESOLVED


def test_unresolved_with_error():
    res = ValidationResult(
        video_id="x", current_status=CurrentStatus.UNAVAILABLE,
        ownership=Ownership.UNKNOWN, owner_channel_id=None, title=None,
        error_code=ErrorCode.NOT_FOUND, error_message="gone",
    )
    _, _, conf, _ = finding_from_result(res)
    assert conf == Confidence.UNRESOLVED


def test_historical_only_for_wayback_only_unavailable():
    """A Wayback-only candidate whose current metadata can't be verified
    becomes HISTORICAL_ONLY — it never previously did; the old code returned
    UNRESOLVED because it ignored evidence."""
    from validation import derive_confidence
    res = ValidationResult(
        video_id="wb1", current_status=CurrentStatus.UNAVAILABLE,
        ownership=Ownership.UNKNOWN, owner_channel_id=None, title=None,
        error_code=ErrorCode.NOT_FOUND, error_message="gone",
    )
    assert derive_confidence(res, {"wayback_page_reference"}) == Confidence.HISTORICAL_ONLY


def test_historical_only_for_wayback_only_unknown():
    from validation import derive_confidence
    res = _res(CurrentStatus.UNKNOWN, Ownership.UNKNOWN)
    assert derive_confidence(res, {"wayback_page_reference"}) == Confidence.HISTORICAL_ONLY


def test_probable_for_matched_unknown_with_non_wayback_evidence():
    from validation import derive_confidence
    res = _res(CurrentStatus.UNKNOWN, Ownership.MATCHED)
    # Non-wayback evidence: a candidate found in a playlist whose status
    # couldn't be verified. This is the "strong evidence, unverified
    # current status" case -> PROBABLE.
    assert derive_confidence(res, {"public_playlist"}) == Confidence.PROBABLE


def test_mixed_evidence_not_historical_only():
    """If a candidate appears in BOTH a playlist and Wayback, it is not
    wayback-only, so an UNKNOWN+matched result is PROBABLE, not
    HISTORICAL_ONLY."""
    from validation import derive_confidence
    res = _res(CurrentStatus.UNKNOWN, Ownership.MATCHED)
    assert derive_confidence(
        res, {"public_playlist", "wayback_page_reference"}
    ) == Confidence.PROBABLE


def test_different_owner_not_confirmed():
    res = _res(CurrentStatus.UNLISTED, Ownership.DIFFERENT_OWNER)
    status, owner, conf, _ = finding_from_result(res)
    # different_owner unlisted is not a channel match — keep it probable,
    # not confirmed, so it is visible but excluded from default count.
    assert conf != Confidence.CONFIRMED
    assert owner == Ownership.DIFFERENT_OWNER


def test_classify_extraction_failure_private():
    from errors import classify_extraction_failure
    code, msg = classify_extraction_failure(
        RuntimeError("This video is private. Sign in if you've been given access."),
        "vid",
    )
    assert code == ErrorCode.PRIVATE
    assert "vid" in msg


def test_classify_extraction_failure_rate_limited():
    from errors import classify_extraction_failure
    code, _ = classify_extraction_failure(RuntimeError("HTTP Error 429"), "v")
    assert code == ErrorCode.RATE_LIMITED


def test_classify_extraction_failure_unknown():
    from errors import classify_extraction_failure
    code, _ = classify_extraction_failure(ValueError("something odd"), "v")
    assert code == ErrorCode.EXTRACTOR_FAILURE


def test_classify_does_not_match_bare_age_in_webpage():
    """Regression: the prior classifier had a bare 'age' hint that matched
    'webpage'. The classifier must NOT misclassify unrelated text as
    age-restricted."""
    from errors import classify_extraction_failure
    code, _ = classify_extraction_failure(
        RuntimeError("Requested webpage could not be loaded"), "v",
    )
    assert code != ErrorCode.AGE_RESTRICTED
    # Falls through to the generic extractor failure (or network_failure on
    # 'connection' — this msg has neither, so EXTRACTOR_FAILURE).
    assert code == ErrorCode.EXTRACTOR_FAILURE


def test_classify_bot_challenge_specific_phrase():
    from errors import classify_extraction_failure
    code, _ = classify_extraction_failure(
        RuntimeError("Sign in to confirm you're not a bot"), "v",
    )
    assert code == ErrorCode.BOT_CHALLENGE


def test_classify_age_restricted_specific_phrase():
    from errors import classify_extraction_failure
    code, _ = classify_extraction_failure(
        RuntimeError("This video is age-restricted"), "v",
    )
    assert code == ErrorCode.AGE_RESTRICTED


def test_stage_b_options_have_ignoreerrors_false():
    """Stage B validation must set ignoreerrors=False so private/login
    errors propagate as exceptions to the classifier instead of becoming
    None (which got misclassified as not_found)."""
    from validation import _ytdlp_options
    opts = _ytdlp_options(socket_timeout=20, retries=2, extractor_retries=2)
    assert opts["ignoreerrors"] is False


def test_stage_b_classifies_private_when_exception_propagates(monkeypatch):
    """End-to-end-ish: _ytdlp_options(ignoreerrors=False) lets a private
    video exception from yt-dlp reach the classifier -> ErrorCode.PRIVATE,
    not the generic not_found the prior ignoreerrors=True path produced."""
    import yt_dlp
    from validation import validate_video_id

    class _PrivateYDL:
        def __init__(self, opts):
            # Confirm the fix is actually in effect at the call site.
            assert opts["ignoreerrors"] is False
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            raise RuntimeError("This video is private. Sign in if you've been given access.")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _PrivateYDL)
    res = validate_video_id(
        "vid", "UCtarget", socket_timeout=20, retries=2, extractor_retries=2,
    )
    assert res.error_code == ErrorCode.PRIVATE
    assert res.current_status == CurrentStatus.UNAVAILABLE
    assert res.ownership == Ownership.UNKNOWN