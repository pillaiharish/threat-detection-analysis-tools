import httpx
import pytest

from sources import wayback
from jobs import CancellationToken


class FakeCDXRows:
    def __init__(self, rows):
        self._rows = rows

    def __call__(self, *a, **kw):
        return self._rows


def _make_cdx_json(rows):
    header = ["timestamp", "original", "statuscode", "mimetype", "digest"]
    return [header] + [list(r) for r in rows]


def test_collect_wayback_extracts_candidates_and_dedupes(monkeypatch):
    channel = type("C", (), {
        "channel_id": "UCtest", "handle": "@test",
    })()

    captured: list[str] = []

    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            captured.append((url, params))
            if "cdx/search" in url:
                rows = _make_cdx_json([
                    ("20200312145201",
                     "www.youtube.com/channel/UCtest/videos",
                     "200", "text/html", "d1"),
                ])
                class R:
                    status_code = 200
                    def raise_for_status(self): pass
                    def json(self): return rows
                return R()
            class R:
                status_code = 200
                text = ('watch?v=OIuG1bBkfs0 <a href="https://youtu.be/AbCdEf1234-">x</a>'
                        ' "videoId":"OIuG1bBkfs0"')
            return R()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    token = CancellationToken()
    cands, pairs, partials = wayback.collect_wayback_candidates(
        channel, existing_candidates=set(), max_captures=10, timeout=5,
        token=token,
    )
    assert "OIuG1bBkfs0" in cands
    assert "AbCdEf1234-" in cands  # second unique id
    assert all(v in cands for v, _ in pairs)
    # Every evidence row is labelled as Wayback, historical reference.
    assert all(e.type == "wayback_page_reference" for _, e in pairs)
    # No duplicate evidence for same id appears twice in pairs.
    ids = [v for v, _ in pairs]
    assert len(ids) == len(set(ids))


def test_collect_wayback_skips_existing(monkeypatch):
    channel = type("C", (), {"channel_id": "UCt", "handle": None})()
    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            if "cdx/search" in url:
                class R:
                    status_code = 200
                    def raise_for_status(self): pass
                    def json(self): return _make_cdx_json([
                        ("20200101120000", "www.youtube.com/channel/UCt/videos",
                         "200", "text/html", "d1"),
                    ])
                return R()
            class R:
                status_code = 200
                text = "watch?v=OIuG1bBkfs0"
            return R()
    monkeypatch.setattr(httpx, "Client", FakeClient)

    token = CancellationToken()
    cands, pairs, partials = wayback.collect_wayback_candidates(
        channel, existing_candidates={"OIuG1bBkfs0"},
        max_captures=10, timeout=5, token=token,
    )
    assert cands == set()
    assert pairs == []


def test_collect_wayback_records_cdx_failure_as_partial(monkeypatch):
    channel = type("C", (), {"channel_id": "UCt", "handle": None})()
    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            raise httpx.ConnectError("boom")
    monkeypatch.setattr(httpx, "Client", FakeClient)

    token = CancellationToken()
    cands, pairs, partials = wayback.collect_wayback_candidates(
        channel, existing_candidates=set(), max_captures=10, timeout=5,
        token=token,
    )
    assert "CDX query failed" in partials[0]
    assert cands == set()


def test_cancellation_stops_wayback(monkeypatch):
    channel = type("C", (), {"channel_id": "UCt", "handle": None})()
    token = CancellationToken()
    token.cancel()
    with pytest.raises(Exception):
        wayback.collect_wayback_candidates(
            channel, set(), max_captures=10, timeout=5, token=token,
        )