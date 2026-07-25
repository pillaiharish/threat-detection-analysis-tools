"""Dataclass models: channel identity, evidence, findings, scan, results."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from enums import Confidence, CurrentStatus, ErrorCode, Ownership, ScanState


@dataclass(frozen=True)
class ChannelIdentity:
    channel_id: str
    handle: str | None
    title: str | None
    canonical_url: str
    videos_url: str
    shorts_url: str
    streams_url: str
    playlists_url: str


@dataclass(frozen=True)
class Evidence:
    type: str
    source_url: str
    observed_at: datetime
    archive_timestamp: str | None = None
    extraction_pattern: str | None = None
    playlist_id: str | None = None
    playlist_title: str | None = None


@dataclass
class ValidationResult:
    video_id: str
    current_status: CurrentStatus
    ownership: Ownership
    owner_channel_id: str | None
    title: str | None
    error_code: ErrorCode | None = None
    error_message: str | None = None


@dataclass
class VideoFinding:
    video_id: str
    title: str | None
    current_status: CurrentStatus
    ownership: Ownership
    confidence: Confidence
    owner_channel_id: str | None
    refreshed_at: datetime | None
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class ScanRequest:
    scan_id: str
    raw_input: str
    channel: ChannelIdentity | None
    enable_playlists: bool = True
    enable_descriptions: bool = False
    enable_wayback: bool = False
    verify_ownership: bool = True


@dataclass
class ScanSummary:
    scan_id: str
    state: ScanState
    raw_input: str
    channel_id: str | None
    channel_title: str | None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    candidate_count: int = 0
    validated_count: int = 0
    unlisted_match_count: int = 0
    partial_reasons: list[str] = field(default_factory=list)
    error_count: int = 0


def classify_confidence(
    current_status: CurrentStatus,
    ownership: Ownership,
    evidence: list[Evidence],
    historical_only: bool = False,
) -> Confidence:
    """Apply the deterministic confidence rules from the approved design."""
    if current_status == CurrentStatus.UNLISTED and ownership == Ownership.MATCHED:
        return Confidence.CONFIRMED
    if historical_only:
        return Confidence.HISTORICAL_ONLY
    if evidence and ownership == Ownership.MATCHED:
        return Confidence.PROBABLE
    if not evidence or current_status == CurrentStatus.UNKNOWN:
        return Confidence.UNRESOLVED
    return Confidence.PROBABLE