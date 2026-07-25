"""Scan orchestration.

Ties discovery sources together, deduplicates candidate IDs, dispatches
Stage B validation to the extract executor, and persists candidates,
snapshots, immutable evidence rows and errors.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from config import Settings
from enums import Confidence, CurrentStatus, ErrorCode, Ownership, ScanState, SourceName
from errors import ScanCancelledError, classify_extraction_failure
from jobs import CancellationToken
from models import Evidence
from sources import channel as channel_source
from sources import descriptions as desc_source
from sources import playlists as playlist_source
from sources import uploads as uploads_source
from sources import wayback as wayback_source
from validation import finding_from_result, validate_video_id


def new_scan_id() -> str:
    return "scan_" + uuid.uuid4().hex[:24]


def run_scan(
    scan_id: str,
    raw_input: str,
    settings: Settings,
    token: CancellationToken,
    db_path: str,
    *,
    enable_playlists: bool = True,
    enable_descriptions: bool = True,
    enable_wayback: bool = False,
) -> None:
    """Top-level orchestration. Runs inside the scan executor."""
    from inputsafety import parse_channel_input
    import store
    from jobs import get_manager

    started = datetime.now(UTC)
    partial_reasons: list[str] = []
    candidates: set[str] = set()
    evidence_pairs: list[tuple[str, Evidence]] = []

    # Wrap the entire scan so a ScanCancelledError raised anywhere —
    # during channel resolution, candidate collection, _as_completed(),
    # or any raise_if_cancelled() check — always lands at the scan-state
    # flip to CANCELLED rather than propagating out of run_scan and
    # leaving the row stuck at RUNNING.
    try:
        token.raise_if_cancelled()
        parsed = parse_channel_input(raw_input)
        channel = channel_source.resolve_channel(parsed, settings.socket_timeout)
    except ScanCancelledError:
        _finish_cancelled(store, db_path, scan_id)
        return
    except Exception as exc:
        store.update_scan_state(
            db_path, scan_id, ScanState.FAILED,
            finished_at=datetime.now(UTC), error_count=1,
        )
        store.add_scan_error(
            db_path, scan_id, "channel", ErrorCode.EXTRACTOR_FAILURE,
            str(exc), None, datetime.now(UTC),
        )
        return

    # The scan row already exists (created by app.start_scan as a QUEUED
    # placeholder). Fill in the resolved channel id/title and flip to RUNNING.
    store.update_scan_channel(db_path, scan_id, channel.channel_id, channel.title)
    store.update_scan_state(db_path, scan_id, ScanState.RUNNING)

    # Errors emitted inside source collection (below) are recorded into
    # scan_errors immediately so the UI can show them, but a single
    # source_error_count is also tracked so the final scan row's
    # error_count reflects ALL errors (source + validation), not just
    # validation errors. Previously the UI could render "Errors: 0" while
    # error rows were present.
    source_error_count = 0

    # --- Source 1: public playlists -----------------------------------------
    if enable_playlists and settings.enable_playlists:
        store.upsert_scan_source(
            db_path, scan_id, SourceName.PLAYLISTS.value, "running", started_at=started,
        )
        try:
            playlists = playlist_source.enumerate_playlists(
                channel, settings.socket_timeout, token,
            )
            if len(playlists) > settings.max_playlists:
                playlists = playlists[: settings.max_playlists]
                partial_reasons.append(
                    f"Playlists truncated to max_playlists={settings.max_playlists}"
                )
            cands, pairs, p_reasons = playlist_source.collect_playlist_candidates(
                channel, playlists, settings.max_items_per_playlist,
                settings.max_total_candidates, settings.socket_timeout, token,
            )
            candidates |= cands
            evidence_pairs.extend(pairs)
            partial_reasons.extend(p_reasons)
        except ScanCancelledError:
            _finish_cancelled(store, db_path, scan_id)
            return
        except Exception as exc:
            partial_reasons.append(f"playlists source failed: {type(exc).__name__}")
            source_error_count += 1
            store.add_scan_error(
                db_path, scan_id, SourceName.PLAYLISTS.value,
                ErrorCode.EXTRACTOR_FAILURE, str(exc), None, datetime.now(UTC),
            )
        store.upsert_scan_source(
            db_path, scan_id, SourceName.PLAYLISTS.value, "completed",
            item_count=len(candidates), finished_at=datetime.now(UTC),
        )

    # --- Source 2: uploads -> descriptions ----------------------------------
    if enable_descriptions and settings.enable_description_scan:
        store.upsert_scan_source(
            db_path, scan_id, SourceName.DESCRIPTIONS.value, "running", started_at=started,
        )
        try:
            source_page_ids, up_partials = uploads_source.enumerate_public_upload_ids(
                channel, settings.socket_timeout, token,
            )
            partial_reasons.extend(up_partials)
            new_cands, pairs, d_partials = desc_source.collect_description_candidates(
                source_page_ids, candidates,
                settings.max_description_videos,
                settings.description_scan_newest_first,
                settings.socket_timeout, settings.retries, token,
            )
            candidates |= new_cands
            evidence_pairs.extend(pairs)
            partial_reasons.extend(d_partials)
        except ScanCancelledError:
            _finish_cancelled(store, db_path, scan_id)
            return
        except Exception as exc:
            partial_reasons.append(f"descriptions source failed: {type(exc).__name__}")
            source_error_count += 1
            store.add_scan_error(
                db_path, scan_id, SourceName.DESCRIPTIONS.value,
                ErrorCode.EXTRACTOR_FAILURE, str(exc), None, datetime.now(UTC),
            )
        store.upsert_scan_source(
            db_path, scan_id, SourceName.DESCRIPTIONS.value, "completed",
            item_count=len(candidates), finished_at=datetime.now(UTC),
        )

    # --- Source 3: Wayback (optional) ---------------------------------------
    if enable_wayback:
        store.upsert_scan_source(
            db_path, scan_id, SourceName.WAYBACK.value, "running", started_at=started,
        )
        try:
            wb_cands, wb_pairs, wb_partials = wayback_source.collect_wayback_candidates(
                channel, candidates, settings.max_wayback_captures,
                settings.wayback_timeout, token,
                from_date=settings.wayback_from,
                to_date=settings.wayback_to,
                max_pages=settings.max_wayback_pages,
            )
            candidates |= wb_cands
            evidence_pairs.extend(wb_pairs)
            partial_reasons.extend(wb_partials)
        except ScanCancelledError:
            _finish_cancelled(store, db_path, scan_id)
            return
        except Exception as exc:
            partial_reasons.append(f"wayback source failed: {type(exc).__name__}")
            source_error_count += 1
            store.add_scan_error(
                db_path, scan_id, SourceName.WAYBACK.value,
                ErrorCode.EXTRACTOR_FAILURE, str(exc), None, datetime.now(UTC),
            )
        store.upsert_scan_source(
            db_path, scan_id, SourceName.WAYBACK.value, "completed",
            item_count=len(candidates), finished_at=datetime.now(UTC),
        )

    # --- Global candidate limit --------------------------------------------
    if len(candidates) > settings.max_total_candidates:
        partial_reasons.append(
            f"Candidates truncated to max_total_candidates={settings.max_total_candidates}"
        )
        candidates = set(list(candidates)[: settings.max_total_candidates])

    # Persist candidates + immutable evidence rows.
    now = datetime.now(UTC)
    for vid in candidates:
        store.upsert_candidate(db_path, vid, scan_id, channel.channel_id, now)
    for vid, ev in evidence_pairs:
        if vid not in candidates:
            continue
        store.add_evidence(
            db_path, scan_id, vid, ev.type, ev.source_url, ev.observed_at,
            archive_timestamp=ev.archive_timestamp,
            extraction_pattern=ev.extraction_pattern,
            playlist_id=ev.playlist_id, playlist_title=ev.playlist_title,
        )

    # Index evidence types per video so Stage B can derive evidence-aware
    # confidence (e.g. a Wayback-only candidate -> HISTORICAL_ONLY when its
    # current metadata cannot be verified).
    evidence_types_by_video: dict[str, set[str]] = {}
    for vid, ev in evidence_pairs:
        if vid in candidates:
            evidence_types_by_video.setdefault(vid, set()).add(ev.type)

    # --- Stage B: full validation via extract executor ---------------------
    # Zero candidates is *not* automatically COMPLETED. A source that
    # failed entirely (partial_reasons present) with no candidates must be
    # PARTIAL, not "completed with no results", so a total source failure
    # does not masquerade as a clean zero-result success. The final-state
    # rule mirrors the post-validation branch below.
    if not candidates:
        final_state = ScanState.PARTIAL if partial_reasons else ScanState.COMPLETED
        store.update_scan_state(
            db_path, scan_id, final_state, finished_at=datetime.now(UTC),
            candidate_count=0, validated_count=0, unlisted_match_count=0,
            error_count=source_error_count, partial_reasons=partial_reasons,
        )
        return

    manager = get_manager(settings)
    future_map: dict[Any, str] = {}
    for vid in candidates:
        token.raise_if_cancelled()
        fut = manager.extract_executor.submit(
            _validate_one, vid, channel.channel_id, settings,
        )
        future_map[fut] = vid

    validated = 0
    unlisted_matches = 0
    error_count = 0
    try:
        for fut in _as_completed(future_map, token):
            vid = future_map[fut]
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001
                error_count += 1
                code, msg = classify_extraction_failure(exc, vid)
                store.add_scan_error(
                    db_path, scan_id, "validation", code, msg, vid, datetime.now(UTC),
                )
                store.add_snapshot(
                    db_path, vid, scan_id, CurrentStatus.UNKNOWN, Ownership.UNKNOWN,
                    Confidence.UNRESOLVED, None, None, datetime.now(UTC), code, msg,
                )
                continue
            # Derive evidence-aware confidence: a Wayback-only candidate
            # whose metadata cannot be verified now becomes HISTORICAL_ONLY
            # rather than falling through to a generic label.
            ev_types = evidence_types_by_video.get(vid, set())
            status, ownership, confidence, refreshed = finding_from_result(
                res, evidence_types=ev_types,
            )
            if status == CurrentStatus.UNLISTED and ownership == Ownership.MATCHED:
                unlisted_matches += 1
            store.add_snapshot(
                db_path, vid, scan_id, status, ownership, confidence,
                res.owner_channel_id, res.title, refreshed,
                res.error_code, res.error_message,
            )
            if res.error_code is not None:
                error_count += 1
                store.add_scan_error(
                    db_path, scan_id, "validation", res.error_code,
                    res.error_message or "", vid, datetime.now(UTC),
                )
            validated += 1
    except ScanCancelledError:
        _finish_cancelled(store, db_path, scan_id)
        return

    token.raise_if_cancelled()
    # NOTE: final_state is deliberately decoupled from error_count. A scan
    # that emits many equivalent operational warnings (e.g. yt-dlp PO-token
    # / "Requested format is not available" warnings) while still verifying
    # candidate metadata is COMPLETED, not PARTIAL or FAILED. PARTIAL is
    # driven solely by partial_reasons (limits hit). Operational errors are
    # preserved verbatim in scan_errors and grouped only at render time.
    final_state = ScanState.PARTIAL if partial_reasons else ScanState.COMPLETED
    # Total error count = source-collection errors + validation errors, so
    # the UI's 'Errors: N' matches the rendered error rows. Previously
    # source errors were stored in scan_errors but excluded from the count.
    total_error_count = source_error_count + error_count
    store.update_scan_state(
        db_path, scan_id, final_state, finished_at=datetime.now(UTC),
        candidate_count=len(candidates), validated_count=validated,
        unlisted_match_count=unlisted_matches, error_count=total_error_count,
        partial_reasons=partial_reasons,
    )


def _validate_one(vid: str, target_channel_id: str | None, settings: Settings):
    return validate_video_id(
        vid, target_channel_id, settings.socket_timeout,
        settings.retries, settings.extractor_retries,
    )


def _as_completed(future_map: dict[Any, str], token: CancellationToken):
    """concurrent.futures.as_completed that also watches the cancel token."""
    from concurrent.futures import as_completed

    futures = list(future_map.keys())
    for fut in as_completed(futures):
        if token.check():
            for f in futures:
                f.cancel()
            raise ScanCancelledError()
        yield fut


def _finish_cancelled(store, db_path: str, scan_id: str) -> None:
    store.update_scan_state(
        db_path, scan_id, ScanState.CANCELLED, finished_at=datetime.now(UTC),
        partial_reasons=["scan cancelled by user"],
    )