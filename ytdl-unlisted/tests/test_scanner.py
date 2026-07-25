from datetime import UTC, datetime

import pytest

import store as store_mod
from config import Settings
from enums import CurrentStatus, Ownership, ScanState, SourceName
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
        wayback_from=None, wayback_to=None, max_wayback_pages=5,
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
        "scanner.validate_video_id",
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

    findings, _stale = store_mod.findings_for_scan(db, "scan_test")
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


def test_cancel_during_validation_marks_cancelled(monkeypatch, settings, db, channel):
    """Cancelling mid-validation flips the scan to CANCELLED rather than
    leaving the row stuck at RUNNING. Exercises the _as_completed()
    generator path that previously propagated ScanCancelledError out of
    run_scan without calling _finish_cancelled()."""
    monkeypatch.setattr("sources.channel.resolve_channel", lambda parsed, to: channel)
    monkeypatch.setattr("inputsafety.parse_channel_input", lambda raw: object())

    monkeypatch.setattr(
        "sources.playlists.enumerate_playlists", lambda c, to, token: [],
    )
    monkeypatch.setattr(
        "sources.playlists.collect_playlist_candidates",
        lambda c, pl, mi, mc, to, token: (
            {"AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"},
            [
                ("AAAAAAAAAAA", Evidence(type="public_playlist", source_url="u1",
                                          observed_at=datetime.now(UTC), playlist_id="PL1")),
                ("BBBBBBBBBBB", Evidence(type="public_playlist", source_url="u2",
                                          observed_at=datetime.now(UTC), playlist_id="PL1")),
                ("CCCCCCCCCCC", Evidence(type="public_playlist", source_url="u3",
                                          observed_at=datetime.now(UTC), playlist_id="PL2")),
            ],
            [],
        ),
    )
    monkeypatch.setattr(
        "sources.uploads.enumerate_public_upload_ids", lambda c, to, token: (set(), [])
    )
    monkeypatch.setattr(
        "sources.descriptions.collect_description_candidates",
        lambda sp, ex, m, nf, to, r, token: (set(), [], []),
    )

    # Validation: cancel the token before any future resolves. We make the
    # executor's submit record each call and never run, then cancel the
    # token from the consumer side. Use a slow stub + cancel during _as_completed.
    import jobs
    mgr = jobs.get_manager(settings)
    from concurrent.futures import Future
    call_count = {"n": 0}

    def slow_sync_submit(fn, *a, **kw):
        call_count["n"] += 1
        f = Future()
        # Resolve with a normal result so _as_completed yields, but we cancel
        # the token the moment the first future completes.
        try:
            f.set_result(fn(*a, **kw))
        except Exception as exc:
            f.set_exception(exc)
        return f

    monkeypatch.setattr(mgr.extract_executor, "submit", slow_sync_submit)

    monkeypatch.setattr(
        "scanner.validate_video_id",
        lambda vid, target, *a, **kw: _res(vid, CurrentStatus.PUBLIC, Ownership.MATCHED),
    )

    token = CancellationToken()
    store_mod.create_scan(db, "scan_cancel", "@test", None, None, datetime.now(UTC))

    # Wrap _as_completed by cancelling the token on the first iteration via
    # a monkeypatch on _as_completed itself.
    import scanner
    orig_as_completed = scanner._as_completed

    def cancel_on_first(future_map, tok):
        yielded = {"done": False}
        for fut in orig_as_completed(future_map, tok):
            if not yielded["done"]:
                tok.cancel()
                yielded["done"] = True
            yield fut
            # After yielding, the token check inside _as_completed raises
            # ScanCancelledError on the next iteration, which run_scan's
            # outer try should catch.

    monkeypatch.setattr(scanner, "_as_completed", cancel_on_first)

    scanner.run_scan(
        "scan_cancel", "@test", settings, token, db,
        enable_playlists=True, enable_descriptions=True, enable_wayback=False,
    )
    scan = store_mod.get_scan(db, "scan_cancel")
    assert scan["state"] == ScanState.CANCELLED.value, \
        f"expected cancelled, got {scan['state']}"


def test_cancel_endpoint_finds_real_token(monkeypatch, settings, db):
    """The cancel API uses JobManager.cancel(scan_id), which must find the
    single token created in submit_scan — not a phantom token created
    elsewhere. This guards the regression where app.py created a token AND
    submit_scan created another, so cancellation cancelled the wrong one."""
    import jobs
    mgr = jobs.get_manager(settings)

    # Simulate app.start_scan's correct flow: submit a job, then cancel
    # via the public API and confirm the job observed the cancellation.
    observed = {"cancelled": False}

    def job(token_):
        # Block until cancelled.
        while not token_.is_set:
            import time
            time.sleep(0.01)
        observed["cancelled"] = True

    fut = mgr.submit_scan("scan_real_token", job)
    # cancel via the public API (same path as the /cancel endpoint).
    cancelled = mgr.cancel("scan_real_token")
    assert cancelled, "cancel() returned False — token not found"
    # The job should observe the real token within ~1s.
    import time
    deadline = time.time() + 1.0
    while not observed["cancelled"] and time.time() < deadline:
        time.sleep(0.02)
    assert observed["cancelled"], "job did not observe cancellation; " \
        "the cancel endpoint cancelled a phantom token"
    fut.result()  # should return cleanly


def test_source_failure_with_no_candidates_is_partial(monkeypatch, settings, db, channel):
    """A complete source failure producing zero candidates must be PARTIAL,
    not COMPLETED. Otherwise a totally-broken playlist scan would appear as
    a clean zero-result success."""
    monkeypatch.setattr("sources.channel.resolve_channel", lambda parsed, to: channel)
    monkeypatch.setattr("inputsafety.parse_channel_input", lambda raw: object())
    # Playlists source raises entirely, producing no candidates.
    monkeypatch.setattr(
        "sources.playlists.enumerate_playlists",
        lambda c, to, token: (_ for _ in ()).throw(RuntimeError("playlists exploded")),
    )
    monkeypatch.setattr(
        "sources.uploads.enumerate_public_upload_ids", lambda c, to, token: (set(), [])
    )
    monkeypatch.setattr(
        "sources.descriptions.collect_description_candidates",
        lambda sp, ex, m, nf, to, r, token: (set(), [], []),
    )

    token = CancellationToken()
    store_mod.create_scan(db, "scan_srcfail", "@test", None, None, datetime.now(UTC))
    import scanner
    scanner.run_scan(
        "scan_srcfail", "@test", settings, token, db,
        enable_playlists=True, enable_descriptions=True, enable_wayback=False,
    )
    scan = store_mod.get_scan(db, "scan_srcfail")
    assert scan["state"] == ScanState.PARTIAL.value, \
        f"expected partial for source-failure scan, got {scan['state']}"
    assert scan["candidate_count"] == 0


def test_error_count_includes_source_errors(monkeypatch, settings, db, channel):
    """The scan row's error_count must include source-collection errors, not
    only validation errors. Guards the UI showing 'Errors: 0' while error
    rows render below."""
    monkeypatch.setattr("sources.channel.resolve_channel", lambda parsed, to: channel)
    monkeypatch.setattr("inputsafety.parse_channel_input", lambda raw: object())

    # Playlists source yields candidates AND records no error; descriptions
    # source raises, adding 1 source error. Validations all succeed cleanly.
    monkeypatch.setattr(
        "sources.playlists.enumerate_playlists", lambda c, to, token: [],
    )
    monkeypatch.setattr(
        "sources.playlists.collect_playlist_candidates",
        lambda c, pl, mi, mc, to, token: (
            {"AAAAAAAAAAA"},
            [("AAAAAAAAAAA", Evidence(type="public_playlist", source_url="u1",
                                       observed_at=datetime.now(UTC), playlist_id="PL1"))],
            [],
        ),
    )
    # Uploads ok; descriptions raise.
    monkeypatch.setattr(
        "sources.uploads.enumerate_public_upload_ids", lambda c, to, token: (set(), [])
    )
    monkeypatch.setattr(
        "sources.descriptions.collect_description_candidates",
        lambda sp, ex, m, nf, to, r, token: (_ for _ in ()).throw(RuntimeError("desc boom")),
    )
    monkeypatch.setattr(
        "scanner.validate_video_id",
        lambda vid, target, *a, **kw: _res(vid, CurrentStatus.PUBLIC, Ownership.MATCHED),
    )

    import jobs
    from concurrent.futures import Future
    mgr = jobs.get_manager(settings)
    monkeypatch.setattr(mgr.extract_executor, "submit",
        lambda fn, *a, **kw: (lambda f: (f.set_result(fn(*a, **kw)) or f))(Future()))

    token = CancellationToken()
    store_mod.create_scan(db, "scan_errcount", "@test", None, None, datetime.now(UTC))
    import scanner
    scanner.run_scan(
        "scan_errcount", "@test", settings, token, db,
        enable_playlists=True, enable_descriptions=True, enable_wayback=False,
    )
    scan = store_mod.get_scan(db, "scan_errcount")
    # 1 source error (descriptions) + 0 validation errors = 1 total.
    assert scan["error_count"] == 1, \
        f"expected error_count=1 (source error), got {scan['error_count']}"
    # And exactly one error row is stored, matching the count.
    errs = store_mod.list_scan_errors(db, "scan_errcount")
    assert len(errs) == 1
    assert errs[0]["source_name"] == SourceName.DESCRIPTIONS.value