"""Enumerations for scan states, video status, ownership and confidence."""

from __future__ import annotations

from enum import Enum


class ScanState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CurrentStatus(str, Enum):
    UNLISTED = "unlisted"
    PUBLIC = "public"
    PRIVATE = "private"
    MEMBERS_ONLY = "members_only"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class Ownership(str, Enum):
    MATCHED = "matched"
    DIFFERENT_OWNER = "different_owner"
    UNKNOWN = "unknown"


class Confidence(str, Enum):
    CONFIRMED = "confirmed"
    PROBABLE = "probable"
    HISTORICAL_ONLY = "historical_only"
    UNRESOLVED = "unresolved"


class EvidenceType(str, Enum):
    PUBLIC_PLAYLIST = "public_playlist"
    DESCRIPTION_LINK = "description_link"
    WAYBACK_PAGE_REFERENCE = "wayback_page_reference"


class ErrorCode(str, Enum):
    NOT_FOUND = "not_found"
    PRIVATE = "private"
    LOGIN_REQUIRED = "login_required"
    MEMBERS_ONLY = "members_only"
    AGE_RESTRICTED = "age_restricted"
    GEO_BLOCKED = "geo_blocked"
    BOT_CHALLENGE = "bot_challenge"
    RATE_LIMITED = "rate_limited"
    EXTRACTOR_FAILURE = "extractor_failure"
    NETWORK_FAILURE = "network_failure"
    UNKNOWN = "unknown"


class SourceName(str, Enum):
    PLAYLISTS = "playlists"
    DESCRIPTIONS = "descriptions"
    WAYBACK = "wayback"