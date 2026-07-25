import pytest

import videoid


@pytest.mark.parametrize(
    "text,expected",
    [
        ("https://www.youtube.com/watch?v=OIuG1bBkfs0", ["OIuG1bBkfs0"]),
        ("https://youtu.be/OIuG1bBkfs0", ["OIuG1bBkfs0"]),
        ("https://www.youtube.com/embed/OIuG1bBkfs0", ["OIuG1bBkfs0"]),
        ("https://www.youtube.com/shorts/OIuG1bBkfs0", ["OIuG1bBkfs0"]),
        ("https://www.youtube.com/live/OIuG1bBkfs0", ["OIuG1bBkfs0"]),
        # Reordered query string must still be caught.
        ("https://www.youtube.com/watch?list=PLabc&v=OIuG1bBkfs0&t=10",
         ["OIuG1bBkfs0"]),
        # JSON renderer keys.
        ('{"videoRenderer":{"videoId":"OIuG1bBkfs0"}}', ["OIuG1bBkfs0"]),
        ('"videoId":"OIuG1bBkfs0"', ["OIuG1bBkfs0"]),
        # Multiple, with duplicates — order of first appearance preserved.
        ("watch?v=OIuG1bBkfs0 and youtu.be/OIuG1bBkfs0 and watch?v=AbCdEf1234-",
         ["OIuG1bBkfs0", "AbCdEf1234-"]),
        ("no video here", []),
        ("", []),
        # 11-char is the boundary; invalid IDs ignored.
        ("watch?v=SHORT1234 watch?v=Exactly11ch",
         ["Exactly11ch"] if len("Exactly11ch") == 11 else []),
    ],
)
def test_extract_video_ids(text, expected):
    assert videoid.extract_video_ids(text) == expected


def test_is_valid_video_id():
    assert videoid.is_valid_video_id("OIuG1bBkfs0") is True
    assert videoid.is_valid_video_id("AbCdEf1234-") is True
    assert videoid.is_valid_video_id("short") is False
    assert videoid.is_valid_video_id(None) is False
    assert videoid.is_valid_video_id("tooLongFor11ch") is False