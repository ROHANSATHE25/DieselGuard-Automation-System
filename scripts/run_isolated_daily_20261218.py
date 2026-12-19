"""Completely Isolated Daily Tracking Run for 18 December 2026 (DieselGuard 2.0).

Strict isolation guarantees:
- Independent Playwright Chromium profile: runtime/daily_isolated_20261218/browser_profile
- Independent SQLite DB snapshot (via safe read-only online backup): runtime/daily_isolated_20261218/dieselguard_daily.db
- Independent evidence, downloads, and logs under runtime/daily_isolated_20261218/
- Independent output workbook: Desktop/DieselGuard Reports/TRACKING DIESEL_18DEC2026.xlsx
- Zero modification to any active historical run process, DB, browser profile, or output file.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.historical_worker import (
    WADI_GATE_CFG,
    _dismiss_stale_dialogs,
    _write_audit_workbook,
    audit_physical_historical_workbook,
)
from browser.authentication import AuthenticationManager
from browser.locator_registry import LocatorRegistry
from browser.navigation import NavigationController
from browser.session_manager import SessionManager
from core.business_contract import (
    IST,
    MovementPoint,
    TripRecord,
    get_windows_desktop,
    load_gate_config,
    load_settings,
)
from core.fuel_validator import validate_trip_metrics
from core.gate_detector import GateDetector, haversine_meters
from core.reconciliation import reconcile_trip_against_source
from core.trip_calculator import calculate_trip_duration
from core.trip_lifecycle import (
    OperationalStatus,
    reconstruct_vehicle_date_records,
    resolve_overlapping_trips,
)
from core.trip_pairing import pair_gate_events
from core.vehicle_master import VehicleMaster
from fleet_edge.date_time_selector import DateTimeSelector
from fleet_edge.playback_controller import PlaybackController
from fleet_edge.vehicle_selector import VehicleSelector
from reporting.historical_excel_writer import HistoricalExcelWriter
from reporting.template_validator import validate_reference_workbook
from storage.database import Database
from storage.evidence_store import EvidenceStore
from storage.repository import Repository


def setup_isolated_logging(log_file: Path) -> logging.Logger:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger("dieselguard.daily_isolated")


def create_safe_db_snapshot(src_db: Path, dst_db: Path, logger: logging.Logger) -> None:
    """Take a consistent read-only snapshot of the live SQLite DB using SQLite's online backup API."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    if dst_db.exists():
        dst_db.unlink()
    src_uri = f"file:{src_db.as_posix()}?mode=ro"
    src_conn = sqlite3.connect(src_uri, uri=True, timeout=30.0)
    dst_conn = sqlite3.connect(dst_db)
    try:
        src_conn.backup(dst_conn)
        logger.info("Created consistent read-only DB snapshot at %s", dst_db)
    finally:
        dst_conn.close()
        src_conn.close()


def main() -> int:
    report_date = date(2026, 12, 18)
    dates = [report_date]
    start_mono = time.monotonic()

    isolated_dir = PROJECT_ROOT / "runtime" / "daily_isolated_20261218"
    profile_dir = isolated_dir / "browser_profile"
    downloads_dir = isolated_dir / "downloads"
    evidence_dir = isolated_dir / "evidence"
    isolated_db_path = isolated_dir / "dieselguard_daily.db"
    log_file = isolated_dir / "logs" / "daily_20261218.log"
    summary_json_path = isolated_dir / "summary_20261218.json"

    for d in (profile_dir, downloads_dir, evidence_dir, log_file.parent):
        d.mkdir(parents=True, exist_ok=True)

    logger = setup_isolated_logging(log_file)
    logger.info("=== Starting Isolated Daily Tracking Run for %s ===", report_date.isoformat())

    settings = load_settings()
    gate_cfg = load_gate_config()
    ref_path = PROJECT_ROOT / settings["paths"]["reference_workbook"]
    tmpl = validate_reference_workbook(ref_path)
    if not tmpl.valid:
        raise RuntimeError(f"Reference workbook validation failed: {tmpl.errors}")
    master = VehicleMaster.from_reference_workbook(ref_path)
    vehicles = master.vehicles

    # Safe read-only snapshot of existing verified historical DB
    live_db_path = PROJECT_ROOT / settings["paths"]["database_path"]
    create_safe_db_snapshot(live_db_path, isolated_db_path, logger)

    # Output workbook: exact requested filename on Desktop\DieselGuard Reports\
    out_path = get_windows_desktop() / "DieselGuard Reports" / "TRACKING DIESEL_18DEC2026.xlsx"
    if out_path.exists():
        out_path.unlink()

    writer = HistoricalExcelWriter(ref_path, out_path, dates, vehicles)
    writer.ensure_initialized()

    db = Database(isolated_db_path)
    repo = Repository(db)
    evidence = EvidenceStore(evidence_dir)
    run_id = repo.create_run(
        reporting_date=report_date,
        reference_sha256=tmpl.sha256,
        output_path=str(out_path),
        vehicles=vehicles,
    )

    chittapur_detector = GateDetector(gate_cfg, verify_chittapur_lock=True)
    wadi_detector = GateDetector(WADI_GATE_CFG, verify_chittapur_lock=False)
    exceptions: list[dict[str, Any]] = []

    locators = LocatorRegistry()
    fe_cfg = settings["fleet_edge"]
    session = SessionManager(
        profile_dir=profile_dir,
        downloads_dir=downloads_dir,
        headless=False,
        navigation_timeout_ms=fe_cfg["navigation_timeout_ms"],
        action_timeout_ms=fe_cfg["action_timeout_ms"],
    )

    try:
        logger.info("Launching isolated Chromium browser profile at %s", profile_dir)
        page = session.start()
        auth = AuthenticationManager(locators, fe_cfg["login_url"], fe_cfg["base_url"])
        logger.info("WAITING_FOR_MANUAL_LOGIN: Please complete Fleet Edge login in the new browser window.")
        if not auth.ensure_authenticated(page, wait_for_manual_login_seconds=600):
            raise RuntimeError("Fleet Edge manual authentication timed out (600s).")
        logger.info("AUTHENTICATED: Isolated Fleet Edge session is ready. Starting 58-vehicle daily extraction.")

        nav = NavigationController(locators, fe_cfg["playback_url"], fe_cfg["reports_url"])
        playback = PlaybackController(nav, VehicleSelector(locators), DateTimeSelector(locators, nav))

        extraction_cutoff = datetime.now(IST)
        conn = sqlite3.connect(isolated_db_path)
        conn.row_factory = sqlite3.Row

        for idx, v in enumerate(vehicles, start=1):
            reg = v.registration
            all_points: list[MovementPoint] = []
            tech_status = "OK"

            # Load existing verified DB trips (from snapshot) for this vehicle
            existing_rows = conn.execute(
                "SELECT * FROM completed_trips WHERE registration = ? ORDER BY gate_in_time ASC",
                (reg,),
            ).fetchall()
            trips_by_id: dict[str, TripRecord] = {}
            for r in existing_rows:
                gi_d = datetime.fromisoformat(r["gate_in_time"]).astimezone(IST).date()
                trips_by_id[r["trip_id"]] = TripRecord(
                    trip_id=r["trip_id"],
                    vehicle_registration=r["registration"],
                    reporting_date=gi_d,
                    gate_out_time=datetime.fromisoformat(r["gate_out_time"]),
                    gate_in_time=datetime.fromisoformat(r["gate_in_time"]),
                    duration_seconds=float(r["duration_seconds"]),
                    duration_hours=float(r["duration_hours"]),
                    total_km=float(r["total_km"]),
                    total_diesel_litres=float(r["total_diesel_litres"]),
                    source_evidence_ref=r["source_evidence_ref"],
                    excel_row=v.excel_row,
                    excel_committed=bool(r["excel_committed"]),
                    reconciliation_passed=bool(r["reconciliation_passed"]),
                )

            # Load existing verified DB gate events for continuity
            ge_rows = conn.execute(
                "SELECT * FROM gate_events WHERE registration = ? ORDER BY event_timestamp ASC",
                (reg,),
            ).fetchall()
            for ge in ge_rows:
                try:
                    all_points.append(
                        MovementPoint(
                            vehicle_registration=reg,
                            timestamp=datetime.fromisoformat(ge["event_timestamp"]),
                            latitude=float(ge["latitude"]),
                            longitude=float(ge["longitude"]),
                            source_tag="db_gate_event",
                        )
                    )
                except Exception:
                    continue

            # Fetch fresh Last 7 Days telemetry ONLY (do NOT repeat 01-11 Dec historical extraction)
            try:
                _dismiss_stale_dialogs(page)
                ok, st, pts_7d, vin, msg = playback.acquire_movement_history_7d(page, reg, wait_seconds=12.0)
                if ok:
                    all_points.extend(pts_7d)
                    all_points = playback._deduplicate_points(all_points)

                    for det in (chittapur_detector, wadi_detector):
                        if not all_points:
                            break
                        gate_res = det.detect(all_points)
                        pairing = pair_gate_events(gate_res.gate_events, reporting_date_filter=None)
                        for cyc in pairing.completed_cycles:
                            gi_date = cyc.gate_in_time.astimezone(IST).date()
                            if gi_date != report_date:
                                continue
                            tid = TripRecord.build_trip_id(reg, cyc.gate_out_time, cyc.gate_in_time)
                            if tid in trips_by_id:
                                continue
                            _dismiss_stale_dialogs(page)
                            ok_m, st_m, metrics, msg_m = playback.extract_exact_interval_metrics(
                                page, reg, vin, cyc.gate_out_time, cyc.gate_in_time
                            )
                            if ok_m and metrics is not None:
                                ev_path, _ = evidence.save_json_evidence(
                                    run_id, reg, f"daily_{tid[:8]}", metrics.model_dump()
                                )
                                metrics.raw_evidence_ref = str(ev_path)
                                fv = validate_trip_metrics(metrics)
                                if fv.valid:
                                    dur = calculate_trip_duration(cyc.gate_out_time, cyc.gate_in_time)
                                    tr = TripRecord(
                                        trip_id=tid,
                                        vehicle_registration=reg,
                                        reporting_date=gi_date,
                                        gate_out_time=cyc.gate_out_time,
                                        gate_in_time=cyc.gate_in_time,
                                        duration_seconds=dur.duration_seconds,
                                        duration_hours=dur.duration_hours,
                                        total_km=fv.total_km or 0.0,
                                        total_diesel_litres=fv.total_diesel_litres or 0.0,
                                        source_evidence_ref=str(ev_path),
                                        excel_row=v.excel_row,
                                        reconciliation_passed=True,
                                    )
                                    if reconcile_trip_against_source(tr, metrics).passed:
                                        repo.save_completed_trip_and_queue_excel(
                                            run_id, tr, report_date=gi_date, report_path=str(out_path)
                                        )
                                        trips_by_id[tid] = tr
                else:
                    tech_status = st.value
                    logger.warning("[%d/%d] %s: 7d telemetry status=%s (%s)", idx, len(vehicles), reg, tech_status, msg)
            except Exception as exc:
                tech_status = "EXTRACTION_ERROR"
                logger.warning("[%d/%d] %s: Daily extraction error: %s", idx, len(vehicles), reg, exc)

            # Determine verified loading plant purely from geographic proximity
            wadi_hits = sum(
                1 for p in all_points
                if haversine_meters(p.latitude, p.longitude, WADI_GATE_CFG.gate_out.latitude, WADI_GATE_CFG.gate_out.longitude) <= 500.0
            )
            chittapur_hits = sum(
                1 for p in all_points
                if haversine_meters(p.latitude, p.longitude, gate_cfg.gate_out.latitude, gate_cfg.gate_out.longitude) <= 500.0
            )
            if wadi_hits > chittapur_hits and wadi_hits > 0:
                lp_name = "WADI"
                active_gate_cfg = WADI_GATE_CFG
            elif chittapur_hits > 0:
                lp_name = "CHITTAPUR"
                active_gate_cfg = gate_cfg
            else:
                lp_name = None
                active_gate_cfg = gate_cfg

            # Deduplicate overlapping completed trips
            trips_list, rejected_overlaps = resolve_overlapping_trips(list(trips_by_id.values()))
            for ov in rejected_overlaps:
                exceptions.append({
                    "vehicle": reg,
                    "date": ov.gate_in_time.astimezone(IST).date().isoformat(),
                    "trip_id": ov.trip_id,
                    "category": "OVERLAPPING_TRIP_EXCLUDED",
                    "reason": f"Excluded overlapping trip {ov.gate_out_time} -> {ov.gate_in_time}",
                    "state": "DEDUPLICATED",
                })

            recs_by_date = reconstruct_vehicle_date_records(
                vehicle_registration=reg,
                points=all_points,
                completed_trips=trips_list,
                gate_cfg=active_gate_cfg,
                dates=dates,
                extraction_cutoff=extraction_cutoff,
                loading_point_name=lp_name,
                technical_status=tech_status,
            )

            writer.publish_vehicle_dates(recs_by_date)
            logger.info(
                "[%d/%d] %s published (%d record(s): %s)",
                idx,
                len(vehicles),
                reg,
                len(recs_by_date.get(report_date, [])),
                ", ".join(r.vehicle_status.value for r in recs_by_date.get(report_date, [])),
            )

            for rec in recs_by_date.get(report_date, []):
                if rec.vehicle_status == OperationalStatus.STATUS_UNVERIFIED:
                    exceptions.append({
                        "vehicle": reg,
                        "date": report_date.isoformat(),
                        "trip_id": "",
                        "category": "STATUS_UNVERIFIED",
                        "reason": rec.audit_reason,
                        "state": "UNVERIFIED_SOURCE",
                    })

        conn.close()
        repo.finish_run(run_id, "COMPLETED")
    finally:
        session.stop()

    # Mandatory Independent Physical Excel Readback Audit
    xl_audit = audit_physical_historical_workbook(out_path)
    elapsed = time.monotonic() - start_mono
    result_summary = {
        "output_path": str(out_path),
        "file_size_bytes": out_path.stat().st_size if out_path.exists() else 0,
        "worksheets": xl_audit["worksheets"],
        "columns": xl_audit["columns"],
        "approved_vehicles": len(vehicles),
        "excel_vehicles_with_status": xl_audit["vehicles_with_status"],
        "excel_vehicles_with_completed_trips": xl_audit["vehicles_with_completed_trips"],
        "excel_total_rows": xl_audit["total_rows"],
        "excel_blank_status_rows": xl_audit["blank_status_rows"],
        "excel_completed_trips": xl_audit["completed_trips"],
        "excel_overlapping_trips": xl_audit["overlapping_trips"],
        "excel_total_km": xl_audit["total_km"],
        "excel_total_diesel": xl_audit["total_diesel"],
        "excel_paired_mileage_km_per_l": xl_audit["paired_mileage_km_per_l"],
        "excel_status_counts": xl_audit["status_counts"],
        "exception_count": len(exceptions),
        "elapsed_seconds": round(elapsed, 2),
    }

    audit_path = isolated_dir / "DIESELGUARD_DAILY_AUDIT_18DEC2026.xlsx"
    _write_audit_workbook(audit_path, result_summary, exceptions)
    result_summary["audit_path"] = str(audit_path)
    summary_json_path.write_text(json.dumps(result_summary, indent=2), encoding="utf-8")

    print("=== ISOLATED DAILY RUN SUMMARY (18-DEC-2026) ===")
    for k, v in result_summary.items():
        print(f"  {k}: {v}")

    if xl_audit["blank_status_rows"] > 0 or xl_audit["overlapping_trips"] > 0:
        raise RuntimeError(
            f"Physical Excel audit FAILED: blank_status_rows={xl_audit['blank_status_rows']}, "
            f"overlapping_trips={xl_audit['overlapping_trips']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
