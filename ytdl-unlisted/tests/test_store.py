import sqlite3
import threading
from datetime import UTC, datetime

import pytest

import store


@pytest.fixture()
def db(tmp_path):
    p = str(tmp_path / "test.db")
    store.init_db(p)
    return p


def test_init_creates_schema(db):
    conn = store.connect(db)
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    finally:
        conn.close()
    assert {"scans", "video_candidates", "video_snapshots", "evidence",
            "scan_errors", "scan_sources", "schema_version"} <= names


def test_create_and_get_scan(db):
    now = datetime.now(UTC)
    store.create_scan(db, "scan_1", "@foo", "UC123", "Foo", now)
    got = store.get_scan(db, "scan_1")
    assert got["scan_id"] == "scan_1"
    assert got["channel_id"] == "UC123"
    assert got["channel_title"] == "Foo"


def test_active_scan_count(db):
    now = datetime.now(UTC)
    store.create_scan(db, "scan_1", "@foo", "UC123", "Foo", now)
    assert store.active_scan_count(db) == 1
    store.update_scan_state(db, "scan_1", store.ScanState.COMPLETED)
    assert store.active_scan_count(db) == 0


def test_reset_interrupted_scans_marks_running_as_interrupted(db):
    now = datetime.now(UTC)
    store.create_scan(db, "scan_1", "@foo", "UC123", "Foo", now)
    store.create_scan(db, "scan_2", "@bar", "UC456", "Bar", now)
    store.update_scan_state(db, "scan_2", store.ScanState.COMPLETED)
    affected = store.reset_interrupted_scans(db)
    assert affected == 1  # scan_1 was still running
    assert store.get_scan(db, "scan_1")["state"] == store.ScanState.INTERRUPTED.value
    assert store.get_scan(db, "scan_2")["state"] == store.ScanState.COMPLETED.value


def test_evidence_and_snapshot_separated(db):
    now = datetime.now(UTC)
    store.create_scan(db, "scan_1", "@foo", "UC123", "Foo", now)
    store.upsert_candidate(db, "OIuG1bBkfs0", "scan_1", None, now)
    store.upsert_candidate(db, "KKKKKKKKKKK", "scan_1", None, now)
    store.add_evidence(db, "scan_1", "OIuG1bBkfs0", "public_playlist",
                       "https://example.com", now, playlist_id="PL1")
    # Snapshot is mutable; can add another later.
    store.add_snapshot(db, "KKKKKKKKKKK", "scan_1",
                       store.CurrentStatus.UNLISTED, store.Ownership.MATCHED,
                       store.Confidence.CONFIRMED, "UC123", "Title", now)
    store.add_snapshot(db, "OIuG1bBkfs0", "scan_1",
                       store.CurrentStatus.PRIVATE, store.Ownership.UNKNOWN,
                       store.Confidence.UNRESOLVED, None, None, now)

    findings, _stale = store.findings_for_scan(db, "scan_1")
    ids = {f["video_id"] for f in findings}
    assert ids == {"OIuG1bBkfs0", "KKKKKKKKKKK"}


def test_concurrent_candidate_writes(db):
    now = datetime.now(UTC)
    store.create_scan(db, "scan_1", "@foo", "UC123", "Foo", now)

    def writer(i):
        store.upsert_candidate(db, f"vid_{i:04d}", "scan_1", None, now)

    ts = [threading.Thread(target=writer, args=(i,)) for i in range(40)]
    for t in ts: t.start()
    for t in ts: t.join()

    conn = store.connect(db)
    try:
        n = conn.execute("SELECT COUNT(*) FROM video_candidates").fetchone()[0]
    finally:
        conn.close()
    assert n == 40