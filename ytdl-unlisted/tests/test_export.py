from export import csv_safe, write_csv


def test_csv_safe_escapes_formula_prefixes():
    assert csv_safe("=SUM(A1)") == "'=SUM(A1)"
    assert csv_safe("+1+1") == "'+1+1"
    assert csv_safe("-1") == "'-1"
    assert csv_safe("@risk") == "'@risk"
    assert csv_safe("normal title") == "normal title"
    assert csv_safe("") == ""
    assert csv_safe(None) == ""


def test_write_csv_produces_sanitised_rows():
    rows = [
        {"video_id": "A", "title": "=evil"},
        {"video_id": "B", "title": "ok"},
    ]
    out = write_csv(rows, ["video_id", "title"])
    lines = out.strip().splitlines()
    assert lines[0] == "video_id,title"
    assert "A,'=evil" in lines[1]
    assert "B,ok" in lines[2]