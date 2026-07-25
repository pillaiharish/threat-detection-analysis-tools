"""CSV export with formula-injection sanitisation.

Titles beginning with =, +, -, @ can execute as spreadsheet formulas
when opened in Excel/LibreOffice. We prefix them with a single quote.
"""

from __future__ import annotations

import csv
import io
from typing import Iterable


_DANGER_PREFIXES = ("=", "+", "-", "@")


def csv_safe(value: str | None) -> str:
    if not value:
        return ""
    if value[0] in _DANGER_PREFIXES:
        return "'" + value
    return value


def write_csv(rows: Iterable[dict[str, object]], fields: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(fields)
    for row in rows:
        writer.writerow([csv_safe(_as_str(row.get(f))) for f in fields])
    return buf.getvalue()


def _as_str(v: object) -> str:
    if v is None:
        return ""
    return str(v)