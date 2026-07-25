import pytest

from jobs import CancellationToken
from sources import descriptions


class _FakeYDL:
    """Returns a description containing several youtube links."""
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): pass

    def extract_info(self, url, download=False):
        vid = url.rsplit("=", 1)[1]
        desc = {
            "AAAAAAAAAAA": "see also https://www.youtube.com/watch?v=BBBBBBBBBBB",
            "BBBBBBBBBBB": "https://youtu.be/CCCCCCCCCCC and "
                           "watch?list=PLx&v=DDDDDDDDDDD",
            "CCCCCCCCCCC": "no links here",
        }.get(vid, "")
        return {"id": vid, "description": desc}


def test_extracts_only_linked_ids(monkeypatch):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    src_page = {"AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"}
    existing = {"AAAAAAAAAAA"}  # already known; should not be re-added
    new, pairs, partials = descriptions.collect_description_candidates(
        src_page, existing, max_description_videos=250,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    # The channel's own public uploads (src_page) are never candidates,
    # and IDs already known (existing) are not re-added. The only new
    # candidate that survives is DDDDDDDDDDD (linked from BBBBBBBBBBB's
    # description and not itself a public upload).
    assert "AAAAAAAAAAA" not in new
    assert "BBBBBBBBBBB" not in new
    assert "CCCCCCCCCCC" not in new
    assert {"DDDDDDDDDDD"} == new
    assert {(v, e.type) for v, e in pairs} == {
        ("DDDDDDDDDDD", "description_link"),
    }


def test_extracts_cross_linked_upload_when_not_in_src_page(monkeypatch):
    """A separate fake: source page has only AAAAAAAAAAA, which links to
    BBBBBBBBBBB. BBBBBBBBBBB is NOT a public upload here, so it becomes
    a candidate. This documents the intended behaviour."""
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    src_page = {"AAAAAAAAAAA"}
    new, pairs, partials = descriptions.collect_description_candidates(
        src_page, set(), max_description_videos=250,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    assert {"BBBBBBBBBBB"} == new


def test_respects_max_videos(monkeypatch):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    src_page = {"AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"}
    new, pairs, partials = descriptions.collect_description_candidates(
        src_page, set(), max_description_videos=1,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    # newest_first sorts highest string first: CCCCCCCCCCC is scanned only.
    assert new == set()  # CCCCCCCCCCC had no links


def test_cancellation(monkeypatch):
    import yt_dlp
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    token = CancellationToken()
    token.cancel()
    with pytest.raises(Exception):
        descriptions.collect_description_candidates(
            {"AAAAAAAAAAA"}, set(), max_description_videos=10,
            newest_first=True, socket_timeout=20, retries=2, token=token,
        )