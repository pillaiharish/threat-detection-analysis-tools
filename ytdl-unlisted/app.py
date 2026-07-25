"""Flask HTTP application for ytdl-unlisted.

Local-only single-user research tool. One active scan at a time.
HTMX partials drive the poll-and-render flow.

Routes:
  GET  /                       scan form + recent scans
  POST /scan                   create + start scan (returns scan card partial)
  GET  /scan/<id>              scan card partial (HTMX polling target)
  POST /scan/<id>/cancel       cooperative cancel
  GET  /scan/<id>/export       ?format=csv|json
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, url_for

import store
from config import settings
from enums import ScanState
from errors import InvalidChannelInputError, ScanConflictError
from export import write_csv
from jobs import get_manager, shutdown_manager
from scanner import new_scan_id, run_scan

HERE = Path(__file__).resolve().parent
DB_PATH = str(HERE / settings.database_path)


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(HERE / "web" / "templates"),
        static_folder=str(HERE / "web" / "static"),
    )
    app.config["JSON_SORT_KEYS"] = False
    # Disable the reloader when running scans (avoids double-init of executors).
    app.run_kwargs = {"use_reloader": False}  # type: ignore[attr-defined]

    # --- startup -------------------------------------------------------------
    store.init_db(DB_PATH)
    recovered = store.reset_interrupted_scans(DB_PATH)
    if recovered:
        app.logger.info("marked %d interrupted scans as interrupted", recovered)
    get_manager(settings)  # construct executors once

    # --- routes -------------------------------------------------------------

    @app.route("/")
    def index():
        scans = store.list_scans(DB_PATH, limit=20)
        # Decode partial_reasons JSON to a list for the template.
        for s in scans:
            s["partial_reasons"] = _decode_partial(s.get("partial_reasons", "[]"))
        return render_template("index.html", scans=scans)

    @app.route("/scan", methods=["POST"])
    def start_scan():
        raw = (request.form.get("channel") or "").strip()
        if not raw:
            return _scan_error_fragment("channel is required")

        # Validate input shape up front (does not hit the network).
        from inputsafety import parse_channel_input
        try:
            parse_channel_input(raw)
        except InvalidChannelInputError as exc:
            return _scan_error_fragment(str(exc))

        # One active scan at a time.
        if store.active_scan_count(DB_PATH) >= settings.max_active_scans:
            return _scan_error_fragment(
                f"a scan is already running; wait for it to finish or cancel it "
                f"(max_active_scans={settings.max_active_scans})"
            )

        scan_id = new_scan_id()
        enable_playlists = bool(request.form.get("playlists"))
        enable_descriptions = bool(request.form.get("descriptions"))
        enable_wayback = bool(request.form.get("wayback"))

        manager = get_manager(settings)

        # Create a placeholder scan row so GET /scan/<id> works immediately
        # and the HTMX poll view renders while the job starts. run_scan()
        # will later UPDATE this row with the resolved channel id/title.
        store.create_scan(
            DB_PATH, scan_id, raw, None, None, datetime.now(UTC),
        )
        # Mark it queued until run_scan flips it to running + fills channel.
        store.update_scan_state(DB_PATH, scan_id, ScanState.QUEUED)

        # The token is created by JobManager.submit_scan and passed *into*
        # the job via closure. We never touch manager._tokens here — the
        # cancel endpoint calls manager.cancel(scan_id) which finds the one
        # real token that actually drives the scan.
        def job(token):
            try:
                run_scan(
                    scan_id, raw, settings, token, DB_PATH,
                    enable_playlists=enable_playlists,
                    enable_descriptions=enable_descriptions,
                    enable_wayback=enable_wayback,
                )
            finally:
                manager.cleanup_scan(scan_id)

        try:
            manager.submit_scan(scan_id, job)
        except ScanConflictError as exc:
            return _scan_error_fragment(str(exc))

        # For HTMX requests, return the scan-card fragment only (no <html>
        # wrapper) so it swaps cleanly into #scan-result and HTMX can poll
        # #scan-card in place. For non-HTMX POST, redirect to the full page.
        if request.headers.get("HX-Request") == "true":
            scan = store.get_scan(DB_PATH, scan_id)
            scan["partial_reasons"] = _decode_partial(scan.get("partial_reasons", "[]"))
            return render_template(
                "scan_card.html", scan=scan, findings=[], errors=[],
                error_groups=[], partial_reasons=scan["partial_reasons"],
            )
        return redirect(url_for("scan_view", scan_id=scan_id))

    @app.route("/scan/<scan_id>")
    def scan_view(scan_id: str):
        scan = store.get_scan(DB_PATH, scan_id)
        if not scan:
            abort(404)
        scan["partial_reasons"] = _decode_partial(scan.get("partial_reasons", "[]"))
        findings, stale_count = store.findings_for_scan(
            DB_PATH, scan_id, ttl_seconds=settings.snapshot_ttl_seconds,
        )
        errors = store.list_scan_errors(DB_PATH, scan_id)
        error_groups = _group_scan_errors(errors)
        ttl_days = settings.snapshot_stale_days
        # HTMX polls get the bare card fragment; full GET gets the page.
        tmpl = "scan_card.html" if request.headers.get("HX-Request") == "true" else "scan.html"
        return render_template(
            tmpl, scan=scan, findings=findings, errors=errors,
            error_groups=error_groups, partial_reasons=scan["partial_reasons"],
            stale_count=stale_count, stale_days=ttl_days,
        )

    @app.route("/scan/<scan_id>/cancel", methods=["POST"])
    def cancel_scan(scan_id: str):
        manager = get_manager(settings)
        manager.cancel(scan_id)
        scan = store.get_scan(DB_PATH, scan_id)
        if not scan:
            abort(404)
        scan["partial_reasons"] = _decode_partial(scan.get("partial_reasons", "[]"))
        findings, stale_count = store.findings_for_scan(
            DB_PATH, scan_id, ttl_seconds=settings.snapshot_ttl_seconds,
        )
        errors = store.list_scan_errors(DB_PATH, scan_id)
        error_groups = _group_scan_errors(errors)
        tmpl = "scan_card.html" if request.headers.get("HX-Request") == "true" else "scan.html"
        return render_template(
            tmpl, scan=scan, findings=findings, errors=errors,
            error_groups=error_groups, partial_reasons=scan["partial_reasons"],
            stale_count=stale_count, stale_days=settings.snapshot_stale_days,
        )

    @app.route("/scan/<scan_id>/export")
    def export_scan(scan_id: str):
        scan = store.get_scan(DB_PATH, scan_id)
        if not scan:
            abort(404)
        findings, _stale_count = store.findings_for_scan(DB_PATH, scan_id)
        fmt = (request.args.get("format") or "json").lower()

        if fmt == "csv":
            fields = [
                "video_id", "title", "current_status", "ownership",
                "confidence", "owner_channel_id", "refreshed_at",
                "error_code", "error_message", "watch_url",
            ]
            csv_text = write_csv(findings, fields)
            return Response(
                csv_text, mimetype="text/csv",
                headers={"Content-Disposition": f"attachment; filename={scan_id}.csv"},
            )

        # JSON export: include evidence per row.
        enriched = []
        for f in findings:
            row = dict(f)
            row["evidence"] = json.loads(f.get("evidence_json") or "[]")
            row.pop("evidence_json", None)
            enriched.append(row)
        return jsonify({"scan": scan, "findings": enriched})

    @app.errorhandler(404)
    def not_found(_e):
        return Response("<h1>404 — not found</h1>", status=404, mimetype="text/html")

    return app


def _decode_partial(raw: str) -> list[str]:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []


def _group_scan_errors(errors: list[dict]) -> list[dict]:
    """Group equivalent operational errors for display.

    Key: (source_name, error_code). A successful scan can emit many
    equivalent PO-token / format warnings; grouping compresses them
    for readability while preserving every original item inside the
    group's `items` list. Storage in scan_errors is unchanged — this
    is a rendering-time transformation only.
    """
    groups: dict[tuple[str, str], dict] = {}
    for error in errors:
        key = (
            error.get("source_name") or "unknown",
            error.get("error_code") or "unknown",
        )
        group = groups.setdefault(key, {
            "source_name": key[0],
            "error_code": key[1],
            "count": 0,
            "representative_video": None,
            "sample_message": None,
            "entries": [],
        })
        group["count"] += 1
        if group["representative_video"] is None:
            group["representative_video"] = error.get("video_id")
        if group["sample_message"] is None:
            group["sample_message"] = error.get("error_message")
        group["entries"].append(error)
    return list(groups.values())


def _scan_error_fragment(msg: str) -> Response:
    # Render through Jinja so the message is auto-escaped. Previously this
    # interpolated msg into an f-string, reflecting attacker-controlled path
    # text into the response (HTML injection).
    html = render_template("fragments/scan_error.html", msg=msg)
    return Response(html, status=400, mimetype="text/html")


app = create_app()


def main() -> None:
    # Local dev only. Flask's dev server is explicitly not for production.
    app.run(host="127.0.0.1", port=settings.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    try:
        main()
    finally:
        shutdown_manager()