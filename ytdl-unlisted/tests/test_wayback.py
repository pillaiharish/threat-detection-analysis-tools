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


def test_url_patterns_include_non_www_and_handle_without_double_slash():
    """A handle stored as '@name' must produce 'www.youtube.com/@name/*',
    NOT 'www.youtube.com//@name/*'. Also confirm non-www variants are
    included so CDX captures under either host are caught."""
    from models import ChannelIdentity
    ch = ChannelIdentity(
        channel_id="UCtest", handle="@name", title="T",
        canonical_url="", videos_url="", shorts_url="", streams_url="",
        playlists_url="",
    )
    pats = wayback._url_patterns(ch)
    # No double slash anywhere from the handle.
    assert all("//@" not in p for p in pats), f"double-slash in patterns: {pats}"
    assert "www.youtube.com/@name/*" in pats
    assert "www.youtube.com/@name" in pats
    # Non-www variants for the channel-id form are present too.
    assert "youtube.com/channel/UCtest/*" in pats
    assert "youtube.com/channel/UCtest" in pats
    assert "www.youtube.com/channel/UCtest/*" in pats


def test_cdx_pagination_follows_resume_key(monkeypatch):
    """When CDX returns a Resume Key row, query_cdx issues a follow-up
    request with resumeKey and accumulates rows from both pages."""
    from models import ChannelIdentity
    ch = ChannelIdentity(
        channel_id="UCt", handle=None, title="T",
        canonical_url="", videos_url="", shorts_url="", streams_url="",
        playlists_url="",
    )
    page1 = [
        ["timestamp", "original", "statuscode", "mimetype", "digest"],
        ["20200101", "www.youtube.com/channel/UCt/videos", "200", "text/html", "d1"],
        ["20200202", "www.youtube.com/channel/UCt/videos", "200", "text/html", "d2"],
        # Resume marker: original == "Resume Key", timestamp carries the key.
        ["resumehandle", "Resume Key", "", "", ""],
    ]
    page2 = [
        ["timestamp", "original", "statuscode", "mimetype", "digest"],
        ["20200303", "www.youtube.com/channel/UCt/playlists", "200", "text/html", "d3"],
    ]

    class _R:
        def __init__(self, payload): self.payload = payload
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return self.payload

    # First CDX request returns page1 (with resume marker); follow-up
    # requests return page2 (no marker -> stop). Subsequent patterns
    # return a header-only array so query_cdx returns [] cleanly.
    payloads = [page1, page2]

    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            # CDX requests carry the CDX url; archived-page fetches carry
            # an archive.web URL — distinguish by the 'collapse' param.
            if params and "collapse" in params:
                return _R(payloads.pop(0) if payloads else
                          ["timestamp", "original", "statuscode", "mimetype", "digest"])
            return _R("")  # archived page: no ids

    monkeypatch.setattr(httpx, "Client", FakeClient)

    # Spy on query_cdx to capture whether it issued a follow-up with
    # resumeKey. We monkeypatch the resumeKey path indirectly: assert that
    # the first pattern produced 3 rows total (2 from page1 + 1 from page2).
    token = CancellationToken()
    captured_resume: list = []

    orig_query_cdx = wayback.query_cdx

    def spy_query_cdx(url_pattern, *a, **kw):
        # Capture resumeKey on the second page by intercepting the client.
        return orig_query_cdx(url_pattern, *a, **kw)

    # We can't easily intercept resumeKey here without deeper plumbing;
    # instead assert via the row count that pagination advanced. Call
    # query_cdx directly for one pattern.
    import httpx as _httpx
    with _httpx.Client() as fake_c:
        # Replace get on this instance.
        fake_c.get = lambda url, params=None: FakeClient().get(url, params)
        rows = orig_query_cdx(
            "www.youtube.com/channel/UCt/*", max_captures=10, timeout=5,
            token=token, client=fake_c, max_pages=5,
        )
    # 2 rows from page1 + 1 row from page2 = 3 rows.
    assert rows is not None
    assert len(rows) == 3, f"pagination did not advance: got {rows}"
    timestamps = [r["timestamp"] for r in rows]
    assert timestamps == ["20200101", "20200202", "20200303"]


def test_cdx_429_retries_then_succeeds(monkeypatch):
    """A 429 on the first CDX attempt is retried; the second succeeds and
    its rows are returned. Guards the bounded-retry config."""
    from models import ChannelIdentity
    ch = ChannelIdentity(
        channel_id="UCt", handle=None, title="T",
        canonical_url="", videos_url="", shorts_url="", streams_url="",
        playlists_url="",
    )

    page = [
        ["timestamp", "original", "statuscode", "mimetype", "digest"],
        ["20200101", "www.youtube.com/channel/UCt/videos", "200", "text/html", "d1"],
    ]
    calls = {"n": 0}

    class _R:
        def __init__(self, payload, status): self.payload = payload; self.status_code = status
        def raise_for_status(self): pass
        def json(self): return self.payload

    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return _R(None, 429)
            return _R(page, 200)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(wayback, "fetch_and_extract",
                        lambda row, timeout, token, client: ("", []))
    # Speed up the retry so the test doesn't wait the real backoff.
    monkeypatch.setattr(wayback.time, "sleep", lambda _s: None)

    token = CancellationToken()
    _, _, partials = wayback.collect_wayback_candidates(
        ch, set(), max_captures=10, timeout=5, token=token, max_pages=5,
    )
    assert calls["n"] >= 2  # at least one retry
    assert partials == []   # ultimately succeeded -> no partial reason


def test_date_bounds_passed_to_cdx(monkeypatch):
    """from_date/to_date are forwarded to the CDX request as from/to."""
    from models import ChannelIdentity
    ch = ChannelIdentity(
        channel_id="UCt", handle=None, title="T",
        canonical_url="", videos_url="", shorts_url="", streams_url="",
        playlists_url="",
    )
    captured: dict = {}

    class _R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return [["timestamp", "original", "statuscode", "mimetype", "digest"]]

    class FakeClient:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None):
            captured["params"] = params
            return _R()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    token = CancellationToken()
    wayback.collect_wayback_candidates(
        ch, set(), max_captures=10, timeout=5, token=token,
        from_date="20200101", to_date="20201231", max_pages=1,
    )
    assert captured["params"]["from"] == "20200101"
    assert captured["params"]["to"] == "20201231"