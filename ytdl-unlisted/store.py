"""SQLite persistence.

Schema versioning + simple migration functions so later schema changes
do not require users to delete their scan history.

Per the approved design:
  - one connection per operation/thread (never shared across threads);
  - WAL mode, foreign keys on, busy_timeout set;
  - network calls are never made inside a transaction;
  - current snapshots (mutable, timestamped) are separated from
    evidence rows (immutable).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from enums import Confidence, CurrentStatus, ErrorCode, Ownership, ScanState

SCHEMA_VERSION = 1


def connect(path: str) -> sqlite3.Connection:
    """Create a configured connection. Call per operation/thread."""
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    scan_id          TEXT PRIMARY KEY,
    state            TEXT NOT NULL,
    raw_input        TEXT NOT NULL,
    channel_id       TEXT,
    channel_title    TEXT,
    started_at       TEXT,
    finished_at      TEXT,
    candidate_count  INTEGER NOT NULL DEFAULT 0,
    validated_count  INTEGER NOT NULL DEFAULT 0,
    unlisted_match_count INTEGER NOT NULL DEFAULT 0,
    error_count      INTEGER NOT NULL DEFAULT 0,
    partial_reasons  TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS scan_sources (
    scan_id      TEXT NOT NULL,
    source_name  TEXT NOT NULL,
    status       TEXT NOT NULL,
    item_count   INTEGER NOT NULL DEFAULT 0,
    started_at   TEXT,
    finished_at  TEXT,
    PRIMARY KEY (scan_id, source_name),
    FOREIGN KEY (scan_id) REFERENCES scans(scan_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS video_candidates (
    video_id            TEXT PRIMARY KEY,
    first_seen_scan_id  TEXT NOT NULL,
    channel_id_hint     TEXT,
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS video_snapshots (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id             TEXT NOT NULL,
    scan_id              TEXT NOT NULL,
    current_status       TEXT NOT NULL,
    ownership            TEXT NOT NULL,
    owner_channel_id     TEXT,
    title                TEXT,
    confidence           TEXT NOT NULL,
    error_code           TEXT,
    error_message        TEXT,
    refreshed_at         TEXT NOT NULL,
    FOREIGN KEY (video_id) REFERENCES video_candidates(video_id) ON DELETE CASCADE,
    FOREIGN KEY (scan_id) REFERENCES scans(scan_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_snapshots_video ON video_snapshots(video_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_scan ON video_snapshots(scan_id);

CREATE TABLE IF NOT EXISTS evidence (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id             TEXT NOT NULL,
    video_id            TEXT NOT NULL,
    evidence_type       TEXT NOT NULL,
    source_url          TEXT NOT NULL,
    observed_at         TEXT NOT NULL,
    archive_timestamp   TEXT,
    extraction_pattern  TEXT,
    playlist_id         TEXT,
    playlist_title      TEXT,
    FOREIGN KEY (video_id) REFERENCES video_candidates(video_id) ON DELETE CASCADE,
    FOREIGN KEY (scan_id) REFERENCES scans(scan_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_evidence_video ON evidence(video_id);
CREATE INDEX IF NOT EXISTS idx_evidence_scan ON evidence(scan_id);

CREATE TABLE IF NOT EXISTS scan_errors (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id         TEXT NOT NULL,
    source_name     TEXT NOT NULL,
    video_id        TEXT,
    error_code      TEXT NOT NULL,
    error_message   TEXT NOT NULL,
    occurred_at     TEXT NOT NULL,
    FOREIGN KEY (scan_id) REFERENCES scans(scan_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_errors_scan ON scan_errors(scan_id);
"""


def _migrate_v1(conn: sqlite3.Connection) -> None:
    # Ensure the schema_version table exists before we query it.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "  version INTEGER NOT NULL, applied_at TEXT NOT NULL"
        ")"
    )
    cur = conn.execute(
        "SELECT version FROM schema_version ORDER BY version DESC LIMIT 1"
    )
    row = cur.fetchone()
    if row is None:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, datetime.now(UTC).isoformat()),
        )
        conn.commit()
        return
    if row["version"] < SCHEMA_VERSION:
        # Future migrations go here. v1 is the initial schema.
        conn.execute(
            "UPDATE schema_version SET version = ?, applied_at = ? WHERE version = ?",
            (SCHEMA_VERSION, datetime.now(UTC).isoformat(), row["version"]),
        )
        conn.commit()


def init_db(path: str) -> None:
    conn = connect(path)
    try:
        _migrate_v1(conn)
    finally:
        conn.close()


def reset_interrupted_scans(path: str) -> int:
    """On startup, mark running scans as interrupted. Returns count updated.

    Per the approved recovery flow: interrupted scans stay interrupted
    unless the user explicitly requests a resume.
    """
    conn = connect(path)
    try:
        cur = conn.execute(
            "UPDATE scans SET state = ? WHERE state = ?",
            (ScanState.INTERRUPTED.value, ScanState.RUNNING.value),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


# --- scan rows -------------------------------------------------------------


def create_scan(
    path: str,
    scan_id: str,
    raw_input: str,
    channel_id: str | None,
    channel_title: str | None,
    started_at: datetime,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO scans
               (scan_id, state, raw_input, channel_id, channel_title,
                started_at, candidate_count, validated_count,
                unlisted_match_count, error_count, partial_reasons)
               VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, 0, '[]')""",
            (
                scan_id, ScanState.RUNNING.value, raw_input,
                channel_id, channel_title, started_at.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def update_scan_state(
    path: str,
    scan_id: str,
    state: ScanState,
    finished_at: datetime | None = None,
    candidate_count: int | None = None,
    validated_count: int | None = None,
    unlisted_match_count: int | None = None,
    error_count: int | None = None,
    partial_reasons: list[str] | None = None,
) -> None:
    conn = connect(path)
    try:
        sets: list[str] = ["state = ?"]
        params: list[Any] = [state.value]
        if finished_at is not None:
            sets.append("finished_at = ?")
            params.append(finished_at.isoformat())
        if candidate_count is not None:
            sets.append("candidate_count = ?")
            params.append(candidate_count)
        if validated_count is not None:
            sets.append("validated_count = ?")
            params.append(validated_count)
        if unlisted_match_count is not None:
            sets.append("unlisted_match_count = ?")
            params.append(unlisted_match_count)
        if error_count is not None:
            sets.append("error_count = ?")
            params.append(error_count)
        if partial_reasons is not None:
            import json
            sets.append("partial_reasons = ?")
            params.append(json.dumps(partial_reasons))
        params.append(scan_id)
        conn.execute(
            f"UPDATE scans SET {', '.join(sets)} WHERE scan_id = ?", params
        )
        conn.commit()
    finally:
        conn.close()


def update_scan_channel(
    path: str, scan_id: str, channel_id: str | None, channel_title: str | None,
) -> None:
    """Fill in the resolved channel id/title on an existing scan row."""
    conn = connect(path)
    try:
        conn.execute(
            "UPDATE scans SET channel_id = ?, channel_title = ? WHERE scan_id = ?",
            (channel_id, channel_title, scan_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_scan(path: str, scan_id: str) -> dict[str, Any] | None:
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT * FROM scans WHERE scan_id = ?", (scan_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_scans(path: str, limit: int = 50) -> list[dict[str, Any]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT * FROM scans ORDER BY rowid DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def active_scan_count(path: str) -> int:
    """Return the number of scans currently in a running/queued state."""
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM scans WHERE state IN (?, ?)",
            (ScanState.RUNNING.value, ScanState.QUEUED.value),
        ).fetchone()
        return int(row["n"]) if row else 0
    finally:
        conn.close()


# --- sources ---------------------------------------------------------------


def upsert_scan_source(
    path: str, scan_id: str, source_name: str, status: str,
    item_count: int = 0, started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO scan_sources
               (scan_id, source_name, status, item_count, started_at, finished_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(scan_id, source_name) DO UPDATE SET
                 status = excluded.status,
                 item_count = excluded.item_count,
                 started_at = COALESCE(excluded.started_at, scan_sources.started_at),
                 finished_at = COALESCE(excluded.finished_at, scan_sources.finished_at)""",
            (
                scan_id, source_name, status, item_count,
                started_at.isoformat() if started_at else None,
                finished_at.isoformat() if finished_at else None,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def list_scan_sources(path: str, scan_id: str) -> list[dict[str, Any]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT * FROM scan_sources WHERE scan_id = ? ORDER BY source_name",
            (scan_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# --- candidates + snapshots + evidence -------------------------------------


def upsert_candidate(
    path: str, video_id: str, scan_id: str,
    channel_id_hint: str | None, created_at: datetime,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO video_candidates
                 (video_id, first_seen_scan_id, channel_id_hint, created_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(video_id) DO UPDATE SET
                 first_seen_scan_id = video_candidates.first_seen_scan_id,
                 channel_id_hint = COALESCE(
                    video_candidates.channel_id_hint, excluded.channel_id_hint
                 )""",
            (video_id, scan_id, channel_id_hint, created_at.isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def add_snapshot(
    path: str, video_id: str, scan_id: str,
    current_status: CurrentStatus, ownership: Ownership,
    confidence: Confidence,
    owner_channel_id: str | None, title: str | None,
    refreshed_at: datetime,
    error_code: ErrorCode | None = None, error_message: str | None = None,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO video_snapshots
               (video_id, scan_id, current_status, ownership,
                owner_channel_id, title, confidence,
                error_code, error_message, refreshed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                video_id, scan_id, current_status.value, ownership.value,
                owner_channel_id, title, confidence.value,
                error_code.value if error_code else None,
                error_message,
                refreshed_at.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def add_evidence(
    path: str, scan_id: str, video_id: str, evidence_type: str,
    source_url: str, observed_at: datetime,
    archive_timestamp: str | None = None,
    extraction_pattern: str | None = None,
    playlist_id: str | None = None, playlist_title: str | None = None,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO evidence
               (scan_id, video_id, evidence_type, source_url, observed_at,
                archive_timestamp, extraction_pattern, playlist_id, playlist_title)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                scan_id, video_id, evidence_type, source_url,
                observed_at.isoformat(), archive_timestamp,
                extraction_pattern, playlist_id, playlist_title,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def add_scan_error(
    path: str, scan_id: str, source_name: str, error_code: ErrorCode,
    error_message: str, video_id: str | None, occurred_at: datetime,
) -> None:
    conn = connect(path)
    try:
        conn.execute(
            """INSERT INTO scan_errors
               (scan_id, source_name, video_id, error_code, error_message, occurred_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                scan_id, source_name, video_id, error_code.value,
                error_message, occurred_at.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def list_scan_errors(path: str, scan_id: str) -> list[dict[str, Any]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT * FROM scan_errors WHERE scan_id = ? ORDER BY id",
            (scan_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def findings_for_scan(
    path: str, scan_id: str, *, ttl_seconds: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Return (findings, stale_count).

    One row per candidate video with its latest snapshot + evidence.
    Evidence rows are aggregated into a JSON string so the caller can
    decode and render them. Read-only; no network calls.

    If ttl_seconds is provided, each finding is annotated with a
    `stale: bool` flag computed from the snapshot's refreshed_at vs the
    application freshness window (SNAPSHOT_STALE_DAYS). stale_count is
    the number of findings flagged stale. The caller renders a banner
    so a historical snapshot is never presented as current.
    """
    import json
    from datetime import UTC, datetime, timedelta

    conn = connect(path)
    try:
        candidates = conn.execute(
            "SELECT video_id FROM video_snapshots WHERE scan_id = ? "
            "GROUP BY video_id",
            (scan_id,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        stale_count = 0
        now = datetime.now(UTC)
        for c in candidates:
            vid = c["video_id"]
            snap = conn.execute(
                "SELECT * FROM video_snapshots WHERE scan_id = ? "
                "AND video_id = ? ORDER BY refreshed_at DESC LIMIT 1",
                (scan_id, vid),
            ).fetchone()
            ev_rows = conn.execute(
                "SELECT * FROM evidence WHERE scan_id = ? AND video_id = ? "
                "ORDER BY id",
                (scan_id, vid),
            ).fetchall()
            row = dict(snap) if snap else {}
            row["video_id"] = vid
            row["watch_url"] = f"https://www.youtube.com/watch?v={vid}"
            row["evidence"] = [dict(e) for e in ev_rows]
            row["evidence_json"] = json.dumps([dict(e) for e in ev_rows])

            if ttl_seconds is not None and snap and snap["refreshed_at"]:
                try:
                    refreshed = datetime.fromisoformat(snap["refreshed_at"])
                except (ValueError, TypeError):
                    refreshed = None
                if refreshed is not None:
                    age = now - refreshed
                    is_stale = age > timedelta(seconds=ttl_seconds)
                    row["stale"] = is_stale
                    if is_stale:
                        stale_count += 1
                        row["age_days"] = int(age.total_seconds() // 86_400)
                else:
                    row["stale"] = False
            else:
                row["stale"] = False
            out.append(row)
        return out, stale_count
    finally:
        conn.close()