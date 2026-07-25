from datetime import UTC, datetime

import pytest

import store as store_mod
from config import Settings
from enums import CurrentStatus, Ownership, ScanState
from jobs import CancellationToken
from models import ChannelIdentity, Evidence, ValidationResult


@pytest.fixture()
def settings(tmp_path):
    return Settings(
        port=5000, database_path=str(tmp_path / "s.db"),
        max_active_scans=1, concurrency=2,
        max_playlists=50, max_items_per_playlist=500, max_total_candidates=3000,
        enable_playlists=True, enable_description_scan=True,
        max_description_videos=250, description_scan_newest_first=True,
        max_wayback_captures=1000, wayback_timeout=10,
        socket_timeout=20, retries=2, extractor_retries=2,
        snapshot_stale_days=30,
    )


@pytest.fixture()
def db(settings):
    store_mod.init_db(settings.database_path)
    return settings.database_path


@pytest.fixture()
def channel():
    return ChannelIdentity(
        channel_id="UCtest", handle="@test", title="Test",
        canonical_url="https://www.youtube.com/channel/UCtest",
        videos_url="https://www.youtube.com/channel/UCtest/videos",
        shorts_url="https://www.youtube.com/channel/UCtest/shorts",
        streams_url="https://www.youtube.com/channel/UCtest/streams",
        playlists_url="https://www.youtube.com/channel/UCtest/playlists",
    )


def _res(vid, status, ownership, owner="UCtest"):
    return ValidationResult(
        video_id=vid, current_status=status, ownership=ownership,
        owner_channel_id=owner if ownership == Ownership.MATCHED else "UCother",
        title=f"t-{vid}",
        error_code=None, error_message=None,
    )


def test_scan_end_to_end_dedup_and_ownership(
    monkeypatch, settings, db, channel,
):
    # Channel resolution returns our channel identity without hitting network.
    monkeypatch.setattr(
        "sources.channel.resolve_channel",
        lambda parsed, to: channel,
    )
    monkeypatch.setattr(
        "inputsafety.parse_channel_input",
        lambda raw: object(),  # the spy resolve_channel ignores it
    )

    # Playlists source returns three candidate video ids, with one duplicate
    # BBBBBBBBBBB appearing in two playlists (we count candidate once but two
    # evidence rows).
    pl_cands = {"AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"}
    pl_pairs = [
        ("AAAAAAAAAAA", Evidence(
            type="public_playlist", source_url="u1", observed_at=datetime.now(UTC),
            playlist_id="PL1", playlist_title="P1")),
        ("BBBBBBBBBBB", Evidence(
            type="public_playlist", source_url="u2", observed_at=datetime.now(UTC),
            playlist_id="PL1", playlist_title="P1")),
        ("BBBBBBBBBBB", Evidence(
            type="public_playlist", source_url="u3", observed_at=datetime.now(UTC),
            playlist_id="PL2", playlist_title="P2")),
        ("CCCCCCCCCCC", Evidence(
            type="public_playlist", source_url="u4", observed_at=datetime.now(UTC),
            playlist_id="PL2", playlist_title="P2")),
    ]
    monkeypatch.setattr(
        "sources.playlists.enumerate_playlists",
        lambda c, to, token: [],
    )
    monkeypatch.setattr(
        "sources.playlists.collect_playlist_candidates",
        lambda c, pl, mi, mc, to, token: (set(pl_cands), list(pl_pairs), []),
    )

    # Descriptions source returns no new candidates.
    monkeypatch.setattr(
        "sources.uploads.enumerate_public_upload_ids",
        lambda c, to, token: (set(), []),
    )
    monkeypatch.setattr(
        "sources.descriptions.collect_description_candidates",
        lambda sp, ex, m, nf, to, r, token: (set(), [], []),
    )

    # Single thread validation to keep the test deterministic.
    results = {
        "AAAAAAAAAAA": _res("AAAAAAAAAAA", CurrentStatus.UNLISTED, Ownership.MATCHED),
        "BBBBBBBBBBB": _res("BBBBBBBBBBB", CurrentStatus.UNLISTED,
                             Ownership.DIFFERENT_OWNER),
        "CCCCCCCCCCC": _res("CCCCCCCCCCC", CurrentStatus.PUBLIC,
                             Ownership.MATCHED),
    }
    monkeypatch.setattr(
        "validation.validate_video_id",
        lambda vid, target, *a, **kw: results[vid],
    )

    # Force the extract executor to run the work in-thread for determinism.
    import jobs
    mgr = jobs.get_manager(settings)
    # Replace extract_executor.submit with a synchronous runner.
    from concurrent.futures import Future

    def sync_submit(fn, *a, **kw):
        f = Future()
        try:
            f.set_result(fn(*a, **kw))
        except Exception as exc:
            f.set_exception(exc)
        return f
    monkeypatch.setattr(mgr.extract_executor, "submit", sync_submit)

    token = CancellationToken()
    store_mod.create_scan(db, "scan_test", "@test", None, None, datetime.now(UTC))

    import scanner
    scanner.run_scan(
        "scan_test", "@test", settings, token, db,
        enable_playlists=True, enable_descriptions=True, enable_wayback=False,
    )

    scan = store_mod.get_scan(db, "scan_test")
    assert scan["state"] == ScanState.COMPLETED.value
    assert scan["candidate_count"] == 3
    assert scan["validated_count"] == 3
    # Only the matched unlisted video counts.
    assert scan["unlisted_match_count"] == 1

    findings = store_mod.findings_for_scan(db, "scan_test")
    by_id = {f["video_id"]: f for f in findings}
    assert by_id["AAAAAAAAAAA"]["current_status"] == CurrentStatus.UNLISTED.value
    assert by_id["AAAAAAAAAAA"]["ownership"] == Ownership.MATCHED.value
    assert by_id["BBBBBBBBBBB"]["ownership"] == Ownership.DIFFERENT_OWNER.value
    # BBBBBBBBBBB has two evidence rows (one per playlist it appeared in).
    assert len(by_id["BBBBBBBBBBB"]["evidence"]) == 2


def test_scan_records_error_when_resolution_fails(monkeypatch, settings, db):
    monkeypatch.setattr(
        "sources.channel.resolve_channel",
        lambda parsed, to: (_ for _ in ()).throw(RuntimeError("nope")),
    )
    monkeypatch.setattr(
        "inputsafety.parse_channel_input",
        lambda raw: object(),
    )
    token = CancellationToken()
    store_mod.create_scan(db, "scan_err", "@x", None, None, datetime.now(UTC))

    import scanner
    scanner.run_scan(
        "scan_err", "@x", settings, token, db,
        enable_playlists=True, enable_descriptions=True, enable_wayback=False,
    )
    scan = store_mod.get_scan(db, "scan_err")
    assert scan["state"] == ScanState.FAILED.value
    errs = store_mod.list_scan_errors(db, "scan_err")
    assert errs and errs[0]["source_name"] == "channel"