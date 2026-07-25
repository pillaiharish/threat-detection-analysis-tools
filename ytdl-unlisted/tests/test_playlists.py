from datetime import UTC, datetime

import pytest

from jobs import CancellationToken
from models import ChannelIdentity
from sources import playlists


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


class _FakeYDL:
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def extract_info(self, url, download=False):
        if url.endswith("/playlists"):
            return {"entries": [
                {"id": "PL1", "title": "P1", "url": "https://www.youtube.com/playlist?list=PL1"},
                {"id": "PL2", "title": "P2", "url": "https://www.youtube.com/playlist?list=PL2"},
            ]}
        if "list=PL1" in url:
            return {"entries": [
                {"id": "AAAAAAAAAAA"}, {"id": "BBBBBBBBBBB"},
                {"id": "bad"}, {"id": "CCCCCCCCCCC"},
            ]}
        if "list=PL2" in url:
            return {"entries": [{"id": "BBBBBBBBBBB"}]}
        return {}


def test_enumerate_and_collect(monkeypatch, channel):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    pls = playlists.enumerate_playlists(channel, 20, token)
    assert [p["playlist_id"] for p in pls] == ["PL1", "PL2"]

    cands, pairs, partials = playlists.collect_playlist_candidates(
        channel, pls, max_items_per_playlist=500,
        max_total_candidates=3000, socket_timeout=20, token=token,
    )
    assert cands == {"AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"}
    # Each (vid, Evidence) pair has matching video id; one entry per item seen.
    seen = sorted(v for v, _ in pairs)
    assert seen == ["AAAAAAAAAAA", "BBBBBBBBBBB", "BBBBBBBBBBB", "CCCCCCCCCCC"]
    # BBBBBBBBBBB appeared in both playlists — two evidence rows.
    b_pairs = [e for v, e in pairs if v == "BBBBBBBBBBB"]
    assert len(b_pairs) == 2
    # Provenance: the evidence source_url is the PLAYLIST the video was
    # found in (not the video's own watch URL), and extraction_pattern is
    # the truthful 'playlist_item' label.
    for e in b_pairs:
        assert e.source_url.startswith("https://www.youtube.com/playlist?list=PL")
        assert e.extraction_pattern == "playlist_item"
        assert e.playlist_id in ("PL1", "PL2")


def test_item_limit_produces_partial(monkeypatch, channel):
    import yt_dlp

    class _LimitYDL(_FakeYDL):
        def extract_info(self, url, download=False):
            if "list=PL1" in url:
                return {"entries": [{"id": f"{i:011x}"} for i in range(5)]}
            return {}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _LimitYDL)
    token = CancellationToken()
    cands, pairs, partials = playlists.collect_playlist_candidates(
        channel, [{"playlist_id": "PL1", "title": "P1",
                   "url": "https://www.youtube.com/playlist?list=PL1"}],
        max_items_per_playlist=2, max_total_candidates=3000,
        socket_timeout=20, token=token,
    )
    assert len(cands) == 2
    assert any("stopped after 2 items" in p for p in partials)


def test_cancellation_stops_playlists(monkeypatch, channel):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    token.cancel()
    with pytest.raises(Exception):
        playlists.enumerate_playlists(channel, 20, token)