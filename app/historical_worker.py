"""Historical Date-Wise Fleet Tracking Worker — Fleet Edge Only (Zero LR Dependency, DieselGuard 2.0)."""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from browser.authentication import AuthenticationManager
from browser.locator_registry import LocatorRegistry
from browser.navigation import NavigationController
from browser.session_manager import SessionManager
from core.business_contract import (
    IST,
    GateConfig,
    GatePointConfig,
    MovementPoint,
    TripRecord,
    get_project_root,
    load_gate_config,
    load_settings,
)
from core.fuel_validator import validate_trip_metrics
from core.gate_detector import GateDetector
from core.reconciliation import reconcile_trip_against_source
from core.trip_calculator import calculate_trip_duration
from core.trip_lifecycle import (
    DailyVehicleRecord,
    OperationalStatus,
    reconstruct_vehicle_date_records,
    resolve_overlapping_trips,
)
from core.trip_pairing import pair_gate_events
from core.vehicle_master import VehicleMaster
from fleet_edge.date_time_selector import DateTimeSelector
from fleet_edge.playback_controller import PlaybackController
from fleet_edge.vehicle_selector import VehicleSelector
from reporting.historical_excel_writer import HistoricalExcelWriter, resolve_historical_workbook_path
from reporting.template_validator import validate_reference_workbook
from storage.database import Database
from storage.evidence_store import EvidenceStore
from storage.repository import Repository

logger = logging.getLogger("dieselguard.historical")

# GPS-verified ACC Wadi Cement Works loading area (1,233+ pts clustered at 17.0620, 76.9825)
WADI_GATE_CFG = GateConfig(
    contract_version="1.0.0-gps-discovered",
    plant_name="ACC Cement Limited 73-Wadi",
    geofence_name="WADI",
    gate_out=GatePointConfig(latitude=17.0620, longitude=76.9825, directional_radius_meters=120.0, outer_radius_meters=250.0),
    gate_in=GatePointConfig(latitude=17.0620, longitude=76.9825, directional_radius_meters=120.0, outer_radius_meters=250.0),
)


def build_date_range(from_date: date, to_date: date) -> list[date]:
    days = (to_date - from_date).days + 1
    return [from_date + timedelta(days=i) for i in range(max(0, days))]


def _dismiss_stale_dialogs(page: Any) -> None:
    try:
        mask = page.locator(".p-dialog-mask, .custom-date-dlg")
        if mask.count() > 0 and mask.first.is_visible(timeout=500):
            cancel_btn = page.locator(".custom-date-dlg").get_by_text("Cancel", exact=False).first
            if cancel_btn.count() > 0 and cancel_btn.is_visible(timeout=500):
                cancel_btn.click()
                page.wait_for_timeout(300)
                return
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            if mask.first.is_visible(timeout=500):
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
    except Exception:
        pass


def _write_audit_workbook(
    audit_path: Path,
    summary: dict[str, Any],
    exceptions: list[dict[str, Any]],
) -> None:
    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="0B192C")
    header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Sheet 1: Summary
    ws_s = wb.active
    ws_s.title = "Summary"
    ws_s.append(["Metric", "Verified Value"])
    for c in (1, 2):
        cell = ws_s.cell(1, c)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = border
    for k, v in summary.items():
        ws_s.append([k, str(v)])
    ws_s.column_dimensions["A"].width = 40
    ws_s.column_dimensions["B"].width = 60

    # Sheet 2: Exceptions
    ws_e = wb.create_sheet("Exceptions")
    ex_headers = ["Vehicle", "Date / Interval", "Trip / Record ID", "Category", "Reason", "Resolution State"]
    ws_e.append(ex_headers)
    for c in range(1, len(ex_headers) + 1):
        cell = ws_e.cell(1, c)
        cell.fill = header_fill
        cell.font = header_font
        cell.border = border
    for ex in exceptions:
        ws_e.append([
            ex.get("vehicle", ""),
            ex.get("date", ""),
            ex.get("trip_id", ""),
            ex.get("category", ""),
            ex.get("reason", ""),
            ex.get("state", "OPEN"),
        ])
    for i, w in enumerate([18, 22, 24, 24, 60, 18], start=1):
        ws_e.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    wb.save(audit_path)
    wb.close()


def run_historical_reconciliation(
    from_date: date,
    to_date: date,
    vehicles_filter: Optional[list[str]] = None,
    live: bool = True,
) -> dict:
    """Execute Fleet Edge-only historical extraction & locked 9-column workbook publication (Zero LR dependency)."""
    start_mono = time.monotonic()
    root = get_project_root()
    settings = load_settings()
    gate_cfg = load_gate_config()
    ref_path = root / settings["paths"]["reference_workbook"]
    tmpl = validate_reference_workbook(ref_path)
    master = VehicleMaster.from_reference_workbook(ref_path)

    dates = build_date_range(from_date, to_date)
    out_path = resolve_historical_workbook_path(from_date, to_date)
    if out_path.exists():
        out_path.unlink()
    writer = HistoricalExcelWriter(ref_path, out_path, dates, master.vehicles)
    writer.ensure_initialized()

    db_path = root / settings["paths"]["database_path"]
    db = Database(db_path)
    repo = Repository(db)
    evidence = EvidenceStore(root / settings["paths"]["evidence_dir"])
    run_id = repo.create_run(
        reporting_date=to_date,
        reference_sha256=tmpl.sha256,
        output_path=str(out_path),
        vehicles=master.vehicles,
    )

    if vehicles_filter:
        wanted = {v.strip().upper() for v in vehicles_filter}
        vehicles = [v for v in master.vehicles if v.registration in wanted]
    else:
        vehicles = master.vehicles

    extraction_cutoff = datetime.now(IST)
    status_counts: dict[str, int] = {s.value: 0 for s in OperationalStatus}
    total_completed_trips = 0
    newly_extracted_trips = 0
    total_km = 0.0
    total_diesel = 0.0
    total_combinations = 0
    unique_trucks_with_trips: set[str] = set()
    exceptions: list[dict[str, Any]] = []

    session: Optional[SessionManager] = None
    page: Any = None
    playback: Optional[PlaybackController] = None
    chittapur_detector = GateDetector(gate_cfg, verify_chittapur_lock=True)
    wadi_detector = GateDetector(WADI_GATE_CFG, verify_chittapur_lock=False)

    try:
        if live:
            locators = LocatorRegistry()
            fe_cfg = settings["fleet_edge"]
            session = SessionManager(
                profile_dir=root / settings["paths"]["browser_profile_dir"],
                downloads_dir=root / settings["paths"]["downloads_dir"],
                headless=False,
                navigation_timeout_ms=fe_cfg["navigation_timeout_ms"],
                action_timeout_ms=fe_cfg["action_timeout_ms"],
            )
            page = session.start()
            auth = AuthenticationManager(locators, fe_cfg["login_url"], fe_cfg["base_url"])
            if not auth.ensure_authenticated(page, wait_for_manual_login_seconds=120):
                raise RuntimeError("Fleet Edge authentication required for live historical extraction.")
            nav = NavigationController(locators, fe_cfg["playback_url"], fe_cfg["reports_url"])
            playback = PlaybackController(nav, VehicleSelector(locators), DateTimeSelector(locators, nav))

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        seg_end_2 = datetime(2026, 12, 11, 23, 59, tzinfo=IST)
        seg_start_2 = datetime(2026, 12, 5, 0, 0, tzinfo=IST)
        seg_end_3 = datetime(2026, 12, 5, 0, 0, tzinfo=IST)
        seg_start_3 = datetime(2026, 12, 1, 0, 0, tzinfo=IST)

        for idx, v in enumerate(vehicles, start=1):
            reg = v.registration
            all_points: list[MovementPoint] = []
            tech_status = "OK"

            # Load existing verified DB trips for this vehicle
            existing_rows = conn.execute(
                "SELECT * FROM completed_trips WHERE registration = ? ORDER BY gate_in_time ASC",
                (reg,),
            ).fetchall()
            trips_by_id: dict[str, TripRecord] = {}
            for r in existing_rows:
                gi_d = datetime.fromisoformat(r["gate_in_time"]).astimezone(IST).date()
                if from_date <= gi_d <= to_date:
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

            # Determine loading point purely from geographical / GPS evidence (NO LR dependency)
            # Check if vehicle's verified DB gate_events or live GPS points are near CHITTAPUR or WADI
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

            if live and playback is not None and page is not None:
                try:
                    _dismiss_stale_dialogs(page)
                    ok, st, pts_1, vin, msg = playback.acquire_movement_history_7d(page, reg, wait_seconds=12.0)
                    if ok:
                        all_points.extend(pts_1)
                        for s_start, s_end in ((seg_start_2, seg_end_2), (seg_start_3, seg_end_3)):
                            _dismiss_stale_dialogs(page)
                            ok_s, pts_s = playback.acquire_movement_history_segment(
                                page, reg, vin, s_start, s_end, wait_seconds=12.0
                            )
                            if ok_s and pts_s:
                                all_points.extend(pts_s)
                        all_points = playback._deduplicate_points(all_points)

                        # Detect completed cycles against both Chittapur & Wadi gates
                        for det in (chittapur_detector, wadi_detector):
                            if not all_points:
                                break
                            gate_res = det.detect(all_points)
                            pairing = pair_gate_events(gate_res.gate_events, reporting_date_filter=None)
                            for cyc in pairing.completed_cycles:
                                gi_date = cyc.gate_in_time.astimezone(IST).date()
                                if not (from_date <= gi_date <= to_date):
                                    continue
                                tid = TripRecord.build_trip_id(reg, cyc.gate_out_time, cyc.gate_in_time)
                                if tid in trips_by_id:
                                    continue
                                _dismiss_stale_dialogs(page)
                                ok_m, st_m, metrics, msg_m = playback.extract_exact_interval_metrics(
                                    page, reg, vin, cyc.gate_out_time, cyc.gate_in_time
                                )
                                if ok_m and metrics is not None:
                                    ev_path, _ = evidence.save_json_evidence(run_id, reg, f"hist_{tid[:8]}", metrics.model_dump())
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
                                            newly_extracted_trips += 1
                    else:
                        tech_status = st.value
                except Exception as exc:
                    tech_status = "EXTRACTION_ERROR"
                    logger.warning("[%d/%d] %s: Live historical error: %s", idx, len(vehicles), reg, exc)

            # Determine verified loading plant purely from geographic proximity (NEVER default 0>=0 to CHITTAPUR!)
            from core.gate_detector import haversine_meters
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

            trips_list, rejected_overlaps = resolve_overlapping_trips(list(trips_by_id.values()))
            for ov in rejected_overlaps:
                exceptions.append({
                    "vehicle": reg,
                    "date": ov.gate_in_time.astimezone(IST).date().isoformat(),
                    "trip_id": ov.trip_id,
                    "category": "OVERLAPPING_TRIP_EXCLUDED",
                    "reason": (
                        f"Excluded overlapping/spanning trip {ov.gate_out_time.strftime('%d-%m %H:%M')} -> "
                        f"{ov.gate_in_time.strftime('%d-%m %H:%M')} ({ov.total_km} km / {ov.total_diesel_litres} L) "
                        "to prevent double-counting."
                    ),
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

            # Persist vehicle's complete verified daily snapshots durably into SQLite
            now_iso = datetime.now(IST).isoformat()
            with db.transaction() as tconn:
                for d_k, d_recs in recs_by_date.items():
                    for rec in d_recs:
                        tconn.execute(
                            """
                            INSERT INTO daily_vehicle_snapshots
                            (registration, report_date, record_type, trip_id, from_datetime, to_datetime,
                             duration_hours, total_km, total_diesel_litres, vehicle_status, loading_point,
                             unloading_point, audit_reason, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(registration, report_date, record_type, trip_id) DO UPDATE SET
                                from_datetime = excluded.from_datetime,
                                to_datetime = excluded.to_datetime,
                                duration_hours = excluded.duration_hours,
                                total_km = excluded.total_km,
                                total_diesel_litres = excluded.total_diesel_litres,
                                vehicle_status = excluded.vehicle_status,
                                loading_point = COALESCE(excluded.loading_point, daily_vehicle_snapshots.loading_point),
                                unloading_point = COALESCE(excluded.unloading_point, daily_vehicle_snapshots.unloading_point),
                                audit_reason = excluded.audit_reason,
                                updated_at = excluded.updated_at
                            """,
                            (
                                rec.vehicle_registration,
                                d_k.isoformat(),
                                rec.record_type,
                                rec.trip_id or "",
                                rec.from_datetime.isoformat() if rec.from_datetime else None,
                                rec.to_datetime.isoformat() if rec.to_datetime else None,
                                rec.duration_hours,
                                rec.total_km,
                                rec.total_diesel_litres,
                                rec.vehicle_status.value,
                                rec.loading_point,
                                rec.unloading_point,
                                rec.audit_reason,
                                now_iso,
                            ),
                        )

            writer.publish_vehicle_dates(recs_by_date)

            for d, recs in recs_by_date.items():
                total_combinations += 1
                for rec in recs:
                    status_counts[rec.vehicle_status.value] = status_counts.get(rec.vehicle_status.value, 0) + 1
                    if rec.record_type == "COMPLETED_TRIP":
                        total_completed_trips += 1
                        unique_trucks_with_trips.add(reg)
                        km_v = float(rec.total_km or 0.0)
                        dsl_v = float(rec.total_diesel_litres or 0.0)
                        total_km += km_v
                        total_diesel += dsl_v
                        # Internal mileage review flag (2.5 - 4.5 KM/L) — NEVER added to main Excel
                        if dsl_v > 0:
                            mileage = km_v / dsl_v
                            if mileage < 2.5 or mileage > 4.5:
                                exceptions.append({
                                    "vehicle": reg,
                                    "date": d.isoformat(),
                                    "trip_id": rec.trip_id or "",
                                    "category": "MILEAGE_REVIEW",
                                    "reason": f"Internal mileage {mileage:.2f} KM/L outside 2.5-4.5 review range ({km_v} km / {dsl_v} L).",
                                    "state": "FLAGGED_FOR_REVIEW",
                                })
                    elif rec.vehicle_status == OperationalStatus.STATUS_UNVERIFIED:
                        exceptions.append({
                            "vehicle": reg,
                            "date": d.isoformat(),
                            "trip_id": "",
                            "category": "STATUS_UNVERIFIED",
                            "reason": rec.audit_reason,
                            "state": "UNVERIFIED_SOURCE",
                        })

        conn.close()
        repo.finish_run(run_id, "COMPLETED")
    finally:
        if session is not None:
            session.stop()

    # Mandatory Independent Physical Excel Readback Audit (metrics computed DIRECTLY from saved Excel cells!)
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
        "expected_combinations": len(vehicles) * len(dates),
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

    audit_path = out_path.parent / "DIESELGUARD_AUDIT.xlsx"
    _write_audit_workbook(audit_path, result_summary, exceptions)
    result_summary["audit_path"] = str(audit_path)
    if xl_audit["blank_status_rows"] > 0 or xl_audit["overlapping_trips"] > 0:
        raise RuntimeError(
            f"Physical Excel audit FAILED: blank_status_rows={xl_audit['blank_status_rows']}, "
            f"overlapping_trips={xl_audit['overlapping_trips']}"
        )
    return result_summary


def audit_physical_historical_workbook(workbook_path: Path) -> dict[str, Any]:
    """Independently reopen the saved Excel file and calculate ALL production metrics directly from Excel cells."""
    from collections import Counter

    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    try:
        status_counts: Counter[str] = Counter()
        vehicles_with_status: set[str] = set()
        vehicles_with_completed: set[str] = set()
        completed_intervals: dict[str, list[tuple[datetime, datetime]]] = {}
        total_rows = 0
        blank_status_rows = 0
        completed_trips = 0
        total_km = 0.0
        total_diesel = 0.0
        max_cols = 0

        for sname in wb.sheetnames:
            ws = wb[sname]
            max_cols = max(max_cols, ws.max_column)
            for r in range(3, ws.max_row + 1):
                reg = ws.cell(r, 1).value
                if not reg:
                    continue
                reg_s = str(reg).strip().upper()
                total_rows += 1
                st = ws.cell(r, 7).value
                if not st:
                    blank_status_rows += 1
                    continue
                st_s = str(st).strip()
                status_counts[st_s] += 1
                vehicles_with_status.add(reg_s)
                if st_s == OperationalStatus.TRIP_COMPLETED.value:
                    completed_trips += 1
                    vehicles_with_completed.add(reg_s)
                    km_v = ws.cell(r, 5).value
                    dsl_v = ws.cell(r, 6).value
                    if km_v is not None:
                        total_km += float(km_v)
                    if dsl_v is not None:
                        total_diesel += float(dsl_v)
                    f_dt = ws.cell(r, 2).value
                    t_dt = ws.cell(r, 3).value
                    if isinstance(f_dt, datetime) and isinstance(t_dt, datetime):
                        completed_intervals.setdefault(reg_s, []).append((f_dt, t_dt))

        # Check for overlapping completed trips directly in Excel
        overlapping_trips = 0
        for reg_s, ivs in completed_intervals.items():
            for i in range(len(ivs)):
                for j in range(i + 1, len(ivs)):
                    if ivs[i][0] < ivs[j][1] and ivs[j][0] < ivs[i][1]:
                        overlapping_trips += 1

        return {
            "worksheets": len(wb.sheetnames),
            "columns": max_cols,
            "total_rows": total_rows,
            "blank_status_rows": blank_status_rows,
            "vehicles_with_status": len(vehicles_with_status),
            "vehicles_with_completed_trips": len(vehicles_with_completed),
            "completed_trips": completed_trips,
            "overlapping_trips": overlapping_trips,
            "total_km": round(total_km, 2),
            "total_diesel": round(total_diesel, 2),
            "paired_mileage_km_per_l": round(total_km / total_diesel, 3) if total_diesel > 0 else 0.0,
            "status_counts": dict(status_counts),
        }
    finally:
        wb.close()
