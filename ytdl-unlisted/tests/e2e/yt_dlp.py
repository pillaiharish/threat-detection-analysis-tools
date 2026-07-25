"""yt-dlp stub for the mocked Puppeteer e2e run.

Loaded before the app via PYTHONPATH so this module's `yt_dlp` package
shadows the real one. Exposes a YoutubeDL class whose extract_info()
returns synthetic data:

  - channel resolution: returns channel_id UCtest, title "Test Channel".
  - playlists tab (/playlists): one public playlist PLmock1.
  - playlist items (PLmock1): three candidate ids —
        AAAAAAAAAAA  (public, different owner)
        BBBBBBBBBBB  (unlisted, MATCHED  -> the one confirmed finding)
        CCCCCCCCCCC  (public, matched)
    The Stage B full extraction (validation.py) is also stubbed here by
    returning the matching info for each watch?v=<id> URL.

Scan completes with one confirmed unlisted finding (BBBBBBBBBBB).
"""

from __future__ import annotations


class YoutubeDL:
    _STAGE_B = {
        "AAAAAAAAAAA": {
            "id": "AAAAAAAAAAA", "title": "Public A",
            "channel_id": "UCOTHER", "channel": "Other",
            "availability": "public",
        },
        "BBBBBBBBBBB": {
            "id": "BBBBBBBBBBB", "title": "=evil-title",
            "channel_id": "UCtest", "channel": "Test Channel",
            "availability": "unlisted",
        },
        "CCCCCCCCCCC": {
            "id": "CCCCCCCCCCC", "title": "Public C",
            "channel_id": "UCtest", "channel": "Test Channel",
            "availability": "public",
        },
    }

    def __init__(self, opts=None) -> None:
        self.opts = opts or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        # Channel home (any form) -> channel identity. The resolver fetches
        # either the handle URL or the /channel/UC... URL; accept both.
        if url.endswith("/@test-channel") or url.endswith("/@test-channel/"):
            return {"channel_id": "UCtest", "channel": "Test Channel",
                    "uploader_url": "https://www.youtube.com/@test-channel"}
        if url.endswith("/channel/UCtest") or url.endswith("/channel/UCtest/"):
            return {"channel_id": "UCtest", "channel": "Test Channel",
                    "uploader_url": "https://www.youtube.com/@test-channel"}
        if url.endswith("/playlists"):
            return {"entries": [
                {"id": "PLmock1", "title": "Bonus videos",
                 "url": "https://www.youtube.com/playlist?list=PLmock1"},
            ]}
        if "list=PLmock1" in url:
            return {"entries": [
                {"id": "AAAAAAAAAAA"},
                {"id": "BBBBBBBBBBB"},
                {"id": "CCCCCCCCCCC"},
            ]}
        # Validation stage: watch?v=<id>.
        if "watch?v=" in url:
            vid = url.rsplit("v=", 1)[1].split("&")[0]
            return self._STAGE_B.get(vid, {})
        return {}


# A minimal fake package surface: callers do `import yt_dlp; yt_dlp.YoutubeDL`.
# This module is itself the `yt_dlp` module shadowing the real one.