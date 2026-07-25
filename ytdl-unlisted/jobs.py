"""Background job orchestration.

Per the approved design:
  - scan_executor (max_workers=1) owns orchestration;
  - extract_executor (max_workers=concurrency) owns blocking yt-dlp calls;
  - exactly one active scan at a time (MAX_ACTIVE_SCANS=1);
  - cooperative cancellation via a per-scan CancellationToken (yt-dlp
    sockets cannot be interrupted instantly, but we stop between calls).
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, Callable

from config import Settings
from errors import ScanCancelledError, ScanConflictError


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_set(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise ScanCancelledError()

    def check(self) -> bool:
        """Non-raising check for tight loops."""
        return self._event.is_set()


class JobManager:
    """Owns the two executors and the per-scan cancellation tokens."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.scan_executor = ThreadPoolExecutor(
            max_workers=settings.max_active_scans,
            thread_name_prefix="scan-job",
        )
        self.extract_executor = ThreadPoolExecutor(
            max_workers=settings.concurrency,
            thread_name_prefix="ytdlp-worker",
        )
        self._tokens: dict[str, CancellationToken] = {}
        self._lock = threading.Lock()
        self._active_futures: dict[str, Future[Any]] = {}

    def submit_scan(
        self,
        scan_id: str,
        fn: Callable[["CancellationToken"], Any],
    ) -> Future[Any]:
        """Submit a scan for orchestration.

        Exactly one CancellationToken is created here and passed *into* the
        job via ``fn(token)``. Callers must NOT construct their own token and
        must NOT touch ``self._tokens`` directly — the cancel endpoint calls
        ``cancel(scan_id)``, which looks up this single token. This fixes a
        previous bug where the app and the manager each created a token and
        cancellation cancelled the wrong one.
        """
        with self._lock:
            if len(self._active_futures) >= self.settings.max_active_scans:
                raise ScanConflictError("maximum active scans reached")
            token = CancellationToken()
            self._tokens[scan_id] = token
            future = self.scan_executor.submit(fn, token)
            self._active_futures[scan_id] = future
            return future

    def token_for(self, scan_id: str) -> CancellationToken | None:
        with self._lock:
            return self._tokens.get(scan_id)

    def cancel(self, scan_id: str) -> bool:
        with self._lock:
            token = self._tokens.get(scan_id)
        if token is None:
            return False
        token.cancel()
        return True

    def extract_submit(self, fn: Callable[..., Any]) -> Future[Any]:
        return self.extract_executor.submit(fn)

    def cleanup_scan(self, scan_id: str) -> None:
        with self._lock:
            self._tokens.pop(scan_id, None)
            self._active_futures.pop(scan_id, None)

    def shutdown(self) -> None:
        for token in list(self._tokens.values()):
            token.cancel()
        self.scan_executor.shutdown(wait=False, cancel_futures=True)
        self.extract_executor.shutdown(wait=False, cancel_futures=True)


_global_manager: JobManager | None = None
_global_lock = threading.Lock()


def get_manager(settings: Settings) -> JobManager:
    global _global_manager
    with _global_lock:
        if _global_manager is None:
            _global_manager = JobManager(settings)
        return _global_manager


def shutdown_manager() -> None:
    global _global_manager
    with _global_lock:
        if _global_manager is not None:
            _global_manager.shutdown()
            _global_manager = None