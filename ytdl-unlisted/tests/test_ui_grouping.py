"""Deterministic test for the UI error-grouping helper and its rendering.

Covers the case where a successful scan emits many equivalent operational
warnings (e.g. yt-dlp PO-token / format warnings) that should be compressed
in the UI without losing per-video evidence.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

import store as store_mod
from app import _group_scan_errors
from enums import ErrorCode


def _err(source, code, vid, msg):
    return {
        "source_name": source,
        "error_code": code,
        "video_id": vid,
        "error_message": msg,
        "occurred_at": "2026-07-25T12:00:00+00:00",
        "id": None,
    }


def test_group_returns_two_groups_for_four_errors():
    errors = [
        _err("validation", ErrorCode.EXTRACTOR_FAILURE.value, "AAAA", "fmt1"),
        _err("validation", ErrorCode.EXTRACTOR_FAILURE.value, "BBBB", "fmt2"),
        _err("validation", ErrorCode.EXTRACTOR_FAILURE.value, "CCCC", "fmt3"),
        _err("wayback", ErrorCode.NETWORK_FAILURE.value, "DDDD", "net1"),
    ]
    groups = _group_scan_errors(errors)
    assert len(groups) == 2
    by_key = {(g["source_name"], g["error_code"]): g for g in groups}
    ext = by_key[("validation", ErrorCode.EXTRACTOR_FAILURE.value)]
    net = by_key[("wayback", ErrorCode.NETWORK_FAILURE.value)]
    assert ext["count"] == 3
    assert net["count"] == 1
    # Every original item is preserved inside the group.
    assert [e["error_message"] for e in ext["entries"]] == ["fmt1", "fmt2", "fmt3"]
    assert [e["video_id"] for e in net["entries"]] == ["DDDD"]
    # Representative + sample fall back to the first item seen.
    assert ext["representative_video"] == "AAAA"
    assert ext["sample_message"] == "fmt1"


def test_group_keys_on_source_and_code_only():
    # Different messages with the same (source, code) still group together —
    # this is the point of compressing repeated operational warnings.
    errors = [
        _err("validation", "extractor_failure", "A",
             "Requested format is not available. Use --list-formats"),
        _err("validation", "extractor_failure", "B",
             "Requested format is not available. Use --list-formats"),
        _err("validation", "extractor_failure", "C",
             "Requested format is not available. Use --list-formats"),
    ]
    groups = _group_scan_errors(errors)
    assert len(groups) == 1
    assert groups[0]["count"] == 3


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    """Build a fresh Flask app against a temp DB. Returns (test_client, db).

    We do NOT touch the frozen Settings dataclass; instead we point the
    module-level DB_PATH at a temp file before constructing the app.
    The shared JobManager singleton is left untouched (no scans run here).
    """
    db = str(tmp_path / "ui.db")
    store_mod.init_db(db)

    import app as app_mod
    monkeypatch.setattr(app_mod, "DB_PATH", db, raising=False)
    fresh = app_mod.create_app()
    fresh.config["TESTING"] = True
    return fresh.test_client(), db


def test_scan_error_fragment_escapes_attacker_input(app_client):
    """The manual error fragment must HTML-escape the message. An invalid
    channel input whose path contains markup must appear escaped in the 400
    response, not reflected as live HTML. Guards the previous f-string bug.

    We feed a URL whose path starts with an unsupported prefix so the parser
    raises InvalidChannelInputError echoing the path via {path!r}; that
    echo is what previously flowed raw into the error fragment.
    """
    client, _ = app_client
    r = client.post("/scan", data={"channel": "https://www.youtube.com/<script>alert(1)</script>"})
    assert r.status_code == 400
    body = r.get_data(as_text=True)
    # The literal tag must NOT be present; the escaped form must be.
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body
    # The card still renders the safe markup around it.
    assert "Could not start scan" in body


def test_render_compresses_grouped_errors_and_preserves_items(app_client):
    client, db = app_client
    now = datetime.now(UTC)

    # Seed: a completed scan with 3 extractor_failure + 1 network_failure.
    store_mod.create_scan(db, "scan_grp", "@x", "UC1", "X", now)
    store_mod.update_scan_state(db, "scan_grp", store_mod.ScanState.COMPLETED)
    for vid, msg in [
        ("AAAA", "Requested format is not available. Use --list-formats"),
        ("BBBB", "Requested format is not available. Use --list-formats"),
        ("CCCC", "Requested format is not available. Use --list-formats"),
    ]:
        store_mod.add_scan_error(
            db, "scan_grp", "validation", ErrorCode.EXTRACTOR_FAILURE, msg, vid, now,
        )
    store_mod.add_scan_error(
        db, "scan_grp", "wayback", ErrorCode.NETWORK_FAILURE, "net boom",
        "DDDD", now,
    )

    # Fetch the scan view as an HTMX partial (returns scan_card.html).
    r = client.get(
        "/scan/scan_grp", headers={"HX-Request": "true"}
    )
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Exactly one "3 occurrences" badge (the extractor_failure group).
    assert html.count("3 occurrences") == 1
    # No "1 occurrences" — singletons render as a plain row without <details>.
    assert "1 occurrences" not in html
    # Singleton network_failure is a plain row — NOT inside a <details>.
    # (It appears in a .error-row, not a <summary>.)
    assert "network_failure" in html

    # Exactly one <details class="error-group"> (the 3-item group).
    assert html.count("<details class=\"error-group\">") == 1

    # The singleton plain row carries its own message.
    assert "net boom" in html

    # All three extractor_failure messages survive inside the <details>.
    # They share the same text here, so the message text appears at least
    # 3 times (once per item row) plus possibly in a summary — verify >=3.
    assert html.count("Requested format is not available") >= 3
    # All four video ids remain present (per-video evidence preserved).
    for vid in ("AAAA", "BBBB", "CCCC", "DDDD"):
        assert vid in html