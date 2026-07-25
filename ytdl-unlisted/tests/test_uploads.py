"""Tests for the uploads source: ordered dedup + dates across tabs."""
from __future__ import annotations

import pytest

from jobs import CancellationToken
from models import ChannelIdentity
from sources import uploads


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
    """Returns tab entries in a fixed order with upload_date fields."""
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): pass

    def extract_info(self, url, download=False):
        if url.endswith("/videos"):
            return {"entries": [
                {"id": "AAAAAAAAAAA", "upload_date": "20240310"},
                {"id": "BBBBBBBBBBB", "upload_date": "20240201"},
                {"id": "ZZZZZZZZZZZ", "upload_date": "20240101"},
            ]}
        if url.endswith("/shorts"):
            # Short overlapping with /videos -> dedup preserves first occurrence.
            return {"entries": [
                {"id": "BBBBBBBBBBB", "upload_date": "20240201"},
                {"id": "CCCCCCCCCCC", "upload_date": "20240101"},
            ]}
        if url.endswith("/streams"):
            return {"entries": [
                {"id": "DDDDDDDDDDD", "upload_date": "20231201"},
            ]}
        return {}


def test_order_preserved_and_deduped_across_tabs(monkeypatch, channel):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    ordered, partials = uploads.enumerate_public_upload_ids(channel, 20, token)
    # No partials, all 4 unique ids, dedup preserves first-seen order across
    # videos -> shorts -> streams.
    assert partials == []
    ids = [vid for vid, _ in ordered]
    assert ids == ["AAAAAAAAAAA", "BBBBBBBBBBB", "ZZZZZZZZZZZ", "CCCCCCCCCCC", "DDDDDDDDDDD"]
    # Upload dates are carried through.
    by_id = dict(ordered)
    assert by_id["AAAAAAAAAAA"] == "20240310"
    assert by_id["DDDDDDDDDDD"] == "20231201"


def test_uploads_returns_list_of_tuples_not_set(monkeypatch, channel):
    """Guard the previous set[str] bug — the description scanner relies on
    the ordered list form to sort newest-first by real upload date."""
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    ordered, _ = uploads.enumerate_public_upload_ids(channel, 20, token)
    assert isinstance(ordered, list)
    assert all(isinstance(t, tuple) and len(t) == 2 for t in ordered)
    assert all(isinstance(vid, str) for vid, _ in ordered)