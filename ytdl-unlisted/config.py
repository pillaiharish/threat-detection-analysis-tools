"""Configuration loaded from environment with approved defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    port: int
    database_path: str
    max_active_scans: int
    concurrency: int

    max_playlists: int
    max_items_per_playlist: int
    max_total_candidates: int

    enable_playlists: bool
    enable_description_scan: bool
    max_description_videos: int
    description_scan_newest_first: bool

    max_wayback_captures: int
    wayback_timeout: int
    wayback_from: str | None    # YYYYMMDD lower bound (inclusive), or None
    wayback_to: str | None      # YYYYMMDD upper bound (inclusive), or None
    max_wayback_pages: int      # max CDX pagination requests per URL pattern

    socket_timeout: int
    retries: int
    extractor_retries: int

    snapshot_stale_days: int

    @property
    def snapshot_ttl_seconds(self) -> int:
        return self.snapshot_stale_days * 86_400


def _opt_str(name: str) -> str | None:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return None
    return raw.strip()


def load_settings(env: dict[str, str] | None = None) -> Settings:
    if env is not None:
        for k, v in env.items():
            os.environ.setdefault(k, v)
    return Settings(
        port=_int("PORT", 5000),
        database_path=os.environ.get("DATABASE_PATH", "ytdl-unlisted.db"),
        max_active_scans=_int("MAX_ACTIVE_SCANS", 1),
        concurrency=_int("CONCURRENCY", 3),
        max_playlists=_int("MAX_PLAYLISTS", 50),
        max_items_per_playlist=_int("MAX_ITEMS_PER_PLAYLIST", 500),
        max_total_candidates=_int("MAX_TOTAL_CANDIDATES", 3000),
        enable_playlists=_bool("ENABLE_PLAYLIST_SCAN", True),
        enable_description_scan=_bool("ENABLE_DESCRIPTION_SCAN", True),
        max_description_videos=_int("MAX_DESCRIPTION_VIDEOS", 250),
        description_scan_newest_first=_bool("DESCRIPTION_SCAN_NEWEST_FIRST", True),
        max_wayback_captures=_int("MAX_WAYBACK_CAPTURES", 1000),
        wayback_timeout=_int("WAYBACK_TIMEOUT", 30),
        wayback_from=_opt_str("WAYBACK_FROM"),
        wayback_to=_opt_str("WAYBACK_TO"),
        max_wayback_pages=_int("MAX_WAYBACK_PAGES", 5),
        socket_timeout=_int("SOCKET_TIMEOUT", 20),
        retries=_int("RETRIES", 2),
        extractor_retries=_int("EXTRACTOR_RETRIES", 2),
        snapshot_stale_days=_int("SNAPSHOT_STALE_DAYS", 30),
    )


# A single shared settings instance. Loaded once at import; tests can
# re-import to pick up changes, or construct Settings directly.
settings = load_settings()