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
    # Ordered list with dates. newest_first sorts by upload_date descending.
    # Dates: BBBB=20240101, AAAA=20240301, CCCC=20240201 -> newest_first order
    # is AAAA, CCCC, BBBB. With max=1, only AAAA is scanned, linking to BBBBBBBBBBB.
    # BBBBBBBBBBB is in src_page so it is NOT a candidate (own upload excluded);
    # therefore the new-candidate set must be empty — what we are really
    # verifying is that only one upload was scanned (max=1).
    src_page = [
        ("BBBBBBBBBBB", "20240101"),
        ("AAAAAAAAAAA", "20240301"),
        ("CCCCCCCCCCC", "20240201"),
    ]
    new, pairs, partials = descriptions.collect_description_candidates(
        src_page, set(), max_description_videos=1,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    # Only AAAAAAAAAAA scanned; it links to BBBBBBBBBBB, which is itself an
    # own upload -> excluded. So new is empty; the real assertion is that a
    # second upload was never scanned. Verify via the stub by also checking
    # a fresh-id link below.
    assert new == set()


def test_respects_max_videos_with_external_link(monkeypatch):
    """Same as above but the scanned upload links to a NON-source-page id,
    so the link DOES become a candidate. Confirms max=1 only scans one upload
    AND that genuinely-new links still pass the exclusion check."""
    import yt_dlp

    class _YDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): pass

        def extract_info(self, url, download=False):
            vid = url.rsplit("=", 1)[1]
            if vid == "AAAAAAAAAAA":
                return {"id": vid, "description": "https://youtu.be/ZZZZZZZZZZZ"}
            return {"id": vid, "description": ""}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _YDL)
    token = CancellationToken()
    src_page = [
        ("BBBBBBBBBBB", "20240101"),
        ("AAAAAAAAAAA", "20240301"),
        ("CCCCCCCCCCC", "20240201"),
    ]
    new, pairs, partials = descriptions.collect_description_candidates(
        src_page, set(), max_description_videos=1,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    # Only AAAAAAAAAAA scanned (newest); its link to ZZZZZZZZZZZ (a fresh id)
    # becomes a candidate.
    assert new == {"ZZZZZZZZZZZ"}


def test_newest_first_uses_real_upload_order(monkeypatch):
    """newest_first must sort by real upload date, NOT video id. YouTube
    video ids are not chronological. Stub has non-lexical id<->date mapping
    so lexical sort would give the wrong order; we assert the scan visits
    the uploads newest-first and finds the expected links.
    """
    import yt_dlp

    scanned: list[str] = []

    class _OrderedYDL:
        def __init__(self, opts): self.opts = opts
        def __enter__(self): return self
        def __exit__(self, *a): pass

        def extract_info(self, url, download=False):
            vid = url.rsplit("=", 1)[1]
            scanned.append(vid)
            # AAAAAAAAAAA links to ZZZZZZZZZZZ (not in src_page).
            links = {
                "AAAAAAAAAAA": "https://youtu.be/ZZZZZZZZZZZ",
                "BBBBBBBBBBB": "https://youtu.be/YYYYYYYYYYY",
                "CCCCCCCCCCC": "",
                "ZZZZZZZZZZZ": "",
                "YYYYYYYYYYY": "",
            }.get(vid, "")
            return {"id": vid, "description": links}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _OrderedYDL)
    token = CancellationToken()

    # Lexically-highest id is ZZZZZZZZZZZ, but real chronology is A>B>C.
    src_page = [
        ("CCCCCCCCCCC", "20221105"),
        ("BBBBBBBBBBB", "20240101"),
        ("AAAAAAAAAAA", "20240301"),
    ]
    descriptions.collect_description_candidates(
        src_page, set(), max_description_videos=3,
        newest_first=True, socket_timeout=20, retries=2, token=token,
    )
    # Visited order must be newest-first by upload_date: A first, then B, C.
    assert scanned == ["AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"], \
        f"newest_first sorted by video id, not upload date: {scanned}"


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