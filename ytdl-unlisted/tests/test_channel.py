import pytest

from inputsafety import parse_channel_input
from errors import InvalidChannelInputError


@pytest.mark.parametrize("raw", [
    "@some-handle", "@a.b-c_1",
])
def test_handle_plain(raw):
    p = parse_channel_input(raw)
    assert p.handle == raw
    assert p.channel_id is None


@pytest.mark.parametrize("raw", [
    "UCqVDpXKLmKeBU_yyt_QkItQ",
    "UC_Abc123def_Ghi-jklmnop",  # UC + exactly 22 chars
])
def test_channel_id_plain(raw):
    p = parse_channel_input(raw)
    assert p.channel_id == raw
    # Channel IDs must satisfy UC + 22 chars.
    assert len(raw) == 24 and raw.startswith("UC")


@pytest.mark.parametrize("raw,kind,val", [
    ("https://www.youtube.com/@foo", "handle", "@foo"),
    ("https://youtube.com/@foo/videos", "handle", "@foo"),
    ("https://m.youtube.com/@foo/shorts", "handle", "@foo"),
    ("https://www.youtube.com/channel/UCqVDpXKLmKeBU_yyt_QkItQ", "channel_id",
     "UCqVDpXKLmKeBU_yyt_QkItQ"),
    ("https://www.youtube.com/channel/UCqVDpXKLmKeBU_yyt_QkItQ/playlists",
     "channel_id", "UCqVDpXKLmKeBU_yyt_QkItQ"),
    ("https://www.youtube.com/user/oldname", "legacy_user", "oldname"),
    ("https://www.youtube.com/c/customname", "custom_name", "customname"),
    ("www.youtube.com/@nothscheme", "handle", "@nothscheme"),
])
def test_url_forms(raw, kind, val):
    p = parse_channel_input(raw)
    got = getattr(p, kind)
    assert got == val, f"expected {kind}={val!r}, got {got!r} for {raw!r}"


def test_tab_suffix():
    p = parse_channel_input("https://www.youtube.com/@foo/videos")
    assert p.tab_suffix() == "/videos"
    p = parse_channel_input("https://www.youtube.com/@foo")
    assert p.tab_suffix() is None


@pytest.mark.parametrize("raw", [
    "",
    "   ",
    "https://youtu.be/OIuG1bBkfs0",          # video link, not channel
    "https://example.com/@foo",
    "https://www.youtube.com/watch?v=abc",
    "https://www.youtube.com/playlist?list=PLxxx",
    "just some plain text",
    "https://www.youtube.com/channel/TOOSHORT",
    "UCshort",
    "https://www.youtube.com/@",               # empty handle
])
def test_rejected(raw):
    with pytest.raises(InvalidChannelInputError):
        parse_channel_input(raw)