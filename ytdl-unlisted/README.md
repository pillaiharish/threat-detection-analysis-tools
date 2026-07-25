# ytdl-unlisted

An evidence-based **local** research tool that identifies unlisted
YouTube videos exposed through the channel's public playlists, the
descriptions of public uploads, and archived page references from the
Wayback Machine. It then verifies current availability and channel
ownership where possible.

It does **not** claim to find every unlisted video from a channel.
Videos that were never exposed via a playlist, a public description, or a
public archive cannot be discovered by this or any other tool that does
not bypass YouTube's access controls.

## What it does

1. **Resolve** a supported channel input to a canonical `UC...` channel
   id via yt-dlp flat extraction.
2. **Enumerate** the channel's public `/playlists` tab, then each
   playlist's items flat — these item video IDs are candidates.
3. **Enumerate** public uploads (`/videos`, `/shorts`, `/streams`,
   deduplicated across tabs) only so their descriptions can be inspected
   for YouTube links. The public uploads themselves are never treated
   as candidates.
4. **(Optional) Query the Wayback Machine** CDX index for archived
   channel/playlist/watch pages and extract video IDs from archived
   HTML. Wayback references are historical and do not by themselves
   prove unlisted status or ownership.
5. **Deduplicate** all candidate IDs globally.
6. **Validate** each unique candidate with a full yt-dlp extraction (a
   separate `YoutubeDL` instance per worker thread) to read
   `availability` and `channel_id`.
7. **Classify** every result by:
   - `current_status`: `unlisted` / `public` / `private` /
     `members_only` / `unavailable` / `unknown`
   - `ownership`: `matched` / `different_owner` / `unknown`
   - `confidence`: `confirmed` / `probable` / `historical_only` /
     `unresolved`
8. **Persist** immutable evidence rows separately from timestamped
   current-state snapshots, and **export** sanitised CSV/JSON.

### The ownership fix

The reference app this is based on returned unlisted videos uploaded by
**other** channels when they appeared in the target channel's public
playlists. This tool records `ownership = different_owner` and keeps
those results visible but excludes them from the default "matching
channel" result count.

## Supported channel inputs

Only these reach yt-dlp:

```
@handle
UCxxxxxxxxxxxxxxxxxxxxxx
youtube.com/@handle[/<tab>]
www.youtube.com/@handle[/<tab>]
m.youtube.com/@handle[/<tab>]
youtube.com/channel/UC...
youtube.com/user/legacy-name
youtube.com/c/custom-name
```

`youtu.be` is **not** accepted — it identifies a video, not a channel.

## Quick start

```bash
cd ytdl-unlisted
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env       # optional; defaults are fine for local use
python app.py
# open http://127.0.0.1:5000
```

Sanity-check the pinned yt-dlp version:

```bash
python -m yt_dlp --version
```

## Configuration

All settings come from environment variables (or `.env`); defaults are
shown in `.env.example`. Notable limits:

| Variable | Default | Purpose |
|---|---|---|
| `MAX_ACTIVE_SCANS` | `1` | Single active scan at a time |
| `CONCURRENCY` | `3` | yt-dlp validation worker threads |
| `MAX_PLAYLISTS` | `50` | Playlists enumerated per channel |
| `MAX_ITEMS_PER_PLAYLIST` | `500` | Items per playlist |
| `MAX_TOTAL_CANDIDATES` | `3000` | Global candidate cap |
| `MAX_DESCRIPTION_VIDEOS` | `250` | Public uploads whose descriptions are mined |
| `MAX_WAYBACK_CAPTURES` | `1000` | CDX captures per URL pattern |
| `SNAPSHOT_STALE_DAYS` | `30` | Application freshness policy |
| `WAYBACK_FROM` / `WAYBACK_TO` | (none) | Optional CDX date bounds (YYYYMMDD) |
| `MAX_WAYBACK_PAGES` | `5` | Max CDX pagination requests per URL pattern |

The 30-day freshness policy is a **local application policy**, not a
YouTube API compliance requirement — this tool does not use YouTube
API Services. Snapshots older than `SNAPSHOT_STALE_DAYS` are **labelled
stale** in the UI (a banner + per-row marker) and require a
user-initiated new scan to revalidate; v0.1.0 does **not** auto-refresh
stored snapshots.

## Export

- `GET /scan/<id>/export?format=csv` — CSV with formula-injection
  sanitisation (titles starting with `= + - @` are prefixed with `'`).
- `GET /scan/<id>/export?format=json` — JSON with full evidence rows.

Archived HTML is never rendered; only extracted IDs and evidence
metadata are stored or displayed. Video titles, playlist names and
error messages are auto-escaped by Jinja.

## Tests

Three tiers. The first two are required gates; the third is optional
and network-dependent and may legitimately fail without an application
regression.

### 1. Python unit tests (required)

```bash
pip install -r requirements-dev.txt
pytest tests/
```

Uses mocked yt-dlp and httpx responses; no network calls.

### 2. Deterministic Puppeteer e2e (required)

```bash
cd tests/e2e
npm ci                       # reproducible install via package-lock.json
npm run smoke                # mocked yt-dlp; drives Chrome through the HTMX UI
```

Verifies the full HTTP → scanner → SQLite → HTMX-render → CSV/JSON-export
path, including the ownership-fix classification and CSV formula-injection
sanitisation. yt-dlp is stubbed so the run is deterministic and never
touches the network.

### 3. Live YouTube extraction (optional, manual)

```bash
cd tests/e2e && npm run real     # real yt-dlp against a small public channel
```

Treats `completed`/`partial` as pass; treats rate-limited / bot-challenge /
extractor warnings as a logged `ErrorCode`-classified outcome, not a
failure. Do not run this on every pull request — it depends on YouTube,
yt-dlp extractor compatibility, network conditions and PO-token behaviour.

## Live-scan operational notes

A successful scan may populate `scan_errors` with PO-token or
"Requested format is not available" warnings emitted by yt-dlp while
metadata extraction still completes. These are operational evidence,
not scan failures: the scan's `completed`/`partial` state is driven by
metadata-verification success and partial-result limits, never by the
absence of format-related warnings. Per-error rows are preserved verbatim
in SQLite; the UI groups equivalent `(source, error_code)` events for
readability while retaining every original item inside a disclosure.

## Updating yt-dlp

yt-dlp is pinned in `requirements.lock`. YouTube changes often; when you
upgrade:

```bash
pip install --upgrade yt-dlp
yt-dlp --version              # note new version
# update requirements.lock to match, then re-run:
pytest tests/
```

Do not silently upgrade yt-dlp as part of normal app startup.

## Disclaimer

This project is an **experimental local research utility**. It is not
affiliated with YouTube or the Internet Archive. Users are responsible
for complying with applicable terms of service, laws and content-owner
rights. The application:

- does **not** bypass authentication, access controls or private-video
  restrictions;
- does **not** import cookies, rotate proxies or bypass CAPTCHAs;
- does **not** download videos (metadata only);
- is intended for **local, non-commercial** use only.

YouTube's current Terms restrict accessing the service with automated
means except for compliant public search engines or with prior written
permission; a local personal research tool has a different practical
risk profile from a hosted public service but does not eliminate the
terms issue. Use responsibly.