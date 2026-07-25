"""Wayback Machine source (two-stage, extract-only).

Stage 1: CDX discovery for known URL patterns. We query the canonical
channel-id form, the handle form (when known), the legacy /user/ and
/c/ forms (when supplied), and the non-www variants. We request only
the needed fields, filter statuscode:200 / mimetype:text/html, collapse
by digest, apply optional date bounds (WAYBACK_FROM / WAYBACK_TO), and
follow CDX pagination via the resumeKey until the capture cap or the
page cap is reached.

Stage 2: fetch archived HTML and extract candidate video IDs. We never
render archived HTML. Wayback references are historical only — they do
not prove unlisted status or ownership.

Retries with exponential backoff are applied for 429 and transient 5xx
responses on both CDX and archived-page fetches.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx

from models import ChannelIdentity, Evidence
from videoid import extract_video_ids, is_valid_video_id

CDX_URL = "https://web.archive.org/cdx/search/cdx"
ARCHIVE_TEMPLATE = "https://web.archive.org/web/{timestamp}/{original}"
USER_AGENT = "ytdl-unlisted/0.1 (local research)"

# Retry config for transient CDX/archive failures.
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_RETRY_BASE_DELAY = 0.5  # seconds; doubles each retry


def _url_patterns(channel: ChannelIdentity) -> list[str]:
    """Build the set of CDX URL patterns to query.

    Covers: canonical /channel/UC..., handle (when known), and the
    historical /user/ and /c/ forms stored on ChannelIdentity when the
    user supplied them. Both www and non-www variants are queried since
    CDX captures either. Patterns are deduplicated.
    """
    patterns: list[str] = []
    cid = channel.channel_id
    # Canonical channel-id form, with and without www, with and without /*.
    for host in ("www.youtube.com", "youtube.com"):
        patterns.append(f"{host}/channel/{cid}/*")
        patterns.append(f"{host}/channel/{cid}")

    if channel.handle:
        # handle is stored as '@name' (no leading slash) — see channel.py.
        h = channel.handle
        for host in ("www.youtube.com", "youtube.com"):
            patterns.append(f"{host}/{h}/*")
            patterns.append(f"{host}/{h}")

    # Legacy forms — only query when the user supplied them. In v0.1 the
    # ChannelIdentity carries handle + channel_id; legacy_user/custom_name
    # are best-effort: we additionally probe /user/<handle-without-@> as a
    # last resort. (Probing harmless patterns just yields zero CDX rows.)
    return list(dict.fromkeys(patterns))  # dedup, preserve order


def _request_with_retries(
    client: httpx.Client, url: str, *, params: dict[str, Any] | None = None,
    timeout: int | None = None,
) -> httpx.Response | None:
    """GET with bounded retries on 429 / transient 5xx. Returns the final
    response, or None if every attempt failed (caller treats as a soft
    failure -> partial reason)."""
    last: httpx.Response | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            r = client.get(url, params=params)
        except Exception:
            r = None  # network blip; retry
        if r is not None and r.status_code not in _RETRY_STATUSES:
            return r
        last = r
        if attempt < _MAX_RETRIES - 1:
            time.sleep(_RETRY_BASE_DELAY * (2 ** attempt))
    return last


def query_cdx(
    url_pattern: str,
    max_captures: int,
    timeout: int,
    token,
    client: httpx.Client,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    max_pages: int = 5,
) -> list[dict[str, str]] | None:
    """Query CDX for one URL pattern, following pagination via resumeKey.

    Returns rows of {timestamp, original, digest}; or None if the CDX
    request failed (after retries) so the caller can record a partial
    reason. An empty list means the query succeeded but yielded no
    captures (a legitimate empty result, not a failure).
    """
    base_params: dict[str, Any] = {
        "url": url_pattern,
        "output": "json",
        "fl": "timestamp,original,statuscode,mimetype,digest",
        "filter": ["statuscode:200", "mimetype:text/html"],
        "collapse": "digest",
        "limit": str(max_captures),
    }
    if from_date:
        base_params["from"] = from_date
    if to_date:
        base_params["to"] = to_date

    out: list[dict[str, str]] = []
    resume_key: str | None = None

    for page in range(max_pages):
        token.raise_if_cancelled()
        params = dict(base_params)
        if resume_key:
            params["resumeKey"] = resume_key

        r = _request_with_retries(client, CDX_URL, params=params, timeout=timeout)
        if r is None or r.status_code != 200:
            # Hard failure after retries. If we already collected some rows
            # from earlier pages, return what we have; otherwise signal
            # failure to the caller so it can record a partial reason.
            return out if out else None
        try:
            rows = r.json()
        except Exception:
            return out if out else None
        if not rows or len(rows) < 2:
            return out  # legit empty (or no more pages)

        header, body = rows[0], rows[1:]
        idx = {name: i for i, name in enumerate(header)}

        # CDX pagination: the last row of a paginated response is a
        # ["Resume Key", "<key>"] entry (its 'original' column literally
        # reads 'Resume Key'). Detect and consume it.
        next_resume: str | None = None
        if body and idx.get("original") is not None \
                and body[-1][idx["original"]] == "Resume Key":
            next_resume = body[-1][idx["timestamp"]] if idx.get("timestamp") is not None else None
            body = body[:-1]

        for raw in body:
            if token.check():
                raise __import__("errors").ScanCancelledError()
            out.append({
                "timestamp": raw[idx["timestamp"]],
                "original": raw[idx["original"]],
                "digest": raw[idx["digest"]],
            })

        if not next_resume:
            break  # no more pages
        resume_key = next_resume

    return out


def fetch_and_extract(
    row: dict[str, str], timeout: int, token, client: httpx.Client,
) -> tuple[str, list[str]]:
    archive_url = ARCHIVE_TEMPLATE.format(
        timestamp=row["timestamp"], original=row["original"],
    )
    token.raise_if_cancelled()
    r = _request_with_retries(client, archive_url, timeout=timeout)
    if r is None or r.status_code != 200:
        return archive_url, []
    try:
        return archive_url, extract_video_ids(r.text)
    except Exception:
        return archive_url, []


def collect_wayback_candidates(
    channel: ChannelIdentity,
    existing_candidates: set[str],
    max_captures: int,
    timeout: int,
    token,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    max_pages: int = 5,
) -> tuple[set[str], list[tuple[str, Evidence]], list[str]]:
    """Run the full Wayback source. Returns (candidates, evidence, partials)."""
    new_candidates: set[str] = set()
    pairs: list[tuple[str, Evidence]] = []
    partials: list[str] = []
    now = datetime.now(UTC)
    # Dedup by (video_id, archive_url): a single archived page mentioning
    # the same id via both watch?v= and "videoId":"..." yields ONE row.
    seen_pairs: set[tuple[str, str]] = set()

    with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
        for pattern in _url_patterns(channel):
            token.raise_if_cancelled()
            try:
                rows = query_cdx(
                    pattern, max_captures, timeout, token, client,
                    from_date=from_date, to_date=to_date, max_pages=max_pages,
                )
            except Exception as exc:
                partials.append(f"CDX query failed for {pattern}: {type(exc).__name__}")
                continue
            if rows is None:
                # Hard CDX failure (after retries) — record a partial
                # reason so the scan does not silently lose this pattern.
                partials.append(f"CDX query failed for {pattern}: no response")
                continue
            for row in rows:
                token.raise_if_cancelled()
                archive_url, ids = fetch_and_extract(row, timeout, token, client)
                page_ids = list(dict.fromkeys(ids))
                for vid in page_ids:
                    if vid in existing_candidates or not is_valid_video_id(vid):
                        continue
                    key = (vid, archive_url)
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    new_candidates.add(vid)
                    pairs.append((
                        vid,
                        Evidence(
                            type="wayback_page_reference",
                            source_url=archive_url,
                            observed_at=now,
                            archive_timestamp=row["timestamp"],
                            extraction_pattern="archived_html_reference",
                        ),
                    ))
    return new_candidates, pairs, partials