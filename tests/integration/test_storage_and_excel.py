"""Integration tests for SQLite persistence, duplicate prevention, checkpoints, and progressive Excel publication."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

from core.business_contract import IST, CheckpointStage, TripRecord, get_project_root
from core.reconciliation import reconcile_excel_readback
from core.vehicle_master import VehicleMaster
from reporting.excel_readback import readback_vehicle_row
from reporting.excel_writer import ExcelWriter
from reporting.report_reconciliation import reconcile_workbook_against_trips
from reporting.template_validator import validate_reference_workbook
from storage.checkpoint_manager import CheckpointManager
from storage.database import Database
from storage.repository import Repository


def test_progressive_excel_publish_readback_and_db_idempotency(tmp_path: Path):
    ref_path = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    tmpl = validate_reference_workbook(ref_path)
    assert tmpl.valid
    assert tmpl.vehicle_count == 58

    master = VehicleMaster.from_reference_workbook(ref_path)
    db = Database(tmp_path / "test_dieselguard.db")
    repo = Repository(db)
    cp = CheckpointManager(db)

    out_path = tmp_path / "TRACKING DIESEL.xlsx"
    writer = ExcelWriter(ref_path, out_path)

    run_id = repo.create_run(date(2026, 12, 17), tmpl.sha256, str(out_path), master.vehicles)
    t_out = datetime(2026, 12, 12, 15, 25, tzinfo=IST)
    t_in = datetime(2026, 12, 16, 11, 42, tzinfo=IST)
    trip_id = TripRecord.build_trip_id("KA32AC5208", t_out, t_in)

    trip = TripRecord(
        trip_id=trip_id,
        vehicle_registration="KA32AC5208",
        reporting_date=date(2026, 12, 17),
        gate_out_time=t_out,
        gate_in_time=t_in,
        duration_seconds=(t_in - t_out).total_seconds(),
        duration_hours=round((t_in - t_out).total_seconds() / 3600.0, 4),
        total_km=628.0,
        total_diesel_litres=194.3,
        excel_row=3,
        reconciliation_passed=True,
    )

    # First insert succeeds; identical duplicate is prevented
    assert repo.save_completed_trip_and_queue_excel(run_id, trip) is True
    assert repo.save_completed_trip_and_queue_excel(run_id, trip) is False
    assert len(repo.get_pending_excel_publications()) == 1

    # Progressive Excel publication + physical readback
    row = writer.publish_trip(trip)
    assert row == 3
    rb = readback_vehicle_row(out_path, row)
    check = reconcile_excel_readback(trip, rb.registration, rb.from_datetime, rb.to_datetime, rb.total_km, rb.total_diesel)
    assert check.passed, check.discrepancies

    repo.mark_excel_committed(trip_id, row)
    assert len(repo.get_pending_excel_publications()) == 0

    # Verify reference formulas in column A are preserved
    wb = openpyxl.load_workbook(out_path, data_only=False)
    try:
        ws = wb["DISEL TRACKING"]
        assert str(ws["A3"].value).startswith("=SUBTOTAL(")
    finally:
        wb.close()

    # Checkpoint persistence & resume check
    cp.save_checkpoint(run_id, "KA32AC5208", CheckpointStage.EXCEL_PUBLICATION_COMPLETED, {"row": 3})
    assert CheckpointStage.EXCEL_PUBLICATION_COMPLETED in cp.get_completed_stages(run_id, "KA32AC5208")

    # Full fleet reconciliation report
    committed = repo.get_completed_trips(run_id)
    report = reconcile_workbook_against_trips(out_path, committed, tmp_path / "manifest.json")
    assert report.passed
    assert report.verified_rows == 1


def test_daily_report_filename_and_date_rollover_preservation(tmp_path: Path):
    """Stage 5: Verify exact dated filename pattern and reporting-date rollover preservation."""
    from core.business_contract import format_daily_report_filename

    assert format_daily_report_filename(date(2026, 12, 18)) == "TRACKING DIESEL_18Dec2026.xlsx"
    assert format_daily_report_filename(date(2026, 12, 19)) == "TRACKING DIESEL_19Dec2026.xlsx"
    assert format_daily_report_filename(date(2026, 1, 5)) == "TRACKING DIESEL_05Jan2026.xlsx"

    ref_path = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    day1_path = tmp_path / format_daily_report_filename(date(2026, 12, 18))
    day2_path = tmp_path / format_daily_report_filename(date(2026, 12, 19))

    w1 = ExcelWriter(ref_path, day1_path)
    t1_out = datetime(2026, 12, 17, 10, 0, tzinfo=IST)
    t1_in = datetime(2026, 12, 18, 9, 30, tzinfo=IST)
    trip1 = TripRecord(
        trip_id=TripRecord.build_trip_id("KA32AC5208", t1_out, t1_in),
        vehicle_registration="KA32AC5208",
        reporting_date=date(2026, 12, 18),
        gate_out_time=t1_out,
        gate_in_time=t1_in,
        duration_seconds=(t1_in - t1_out).total_seconds(),
        duration_hours=round((t1_in - t1_out).total_seconds() / 3600.0, 4),
        total_km=512.5,
        total_diesel_litres=160.2,
        excel_row=3,
        reconciliation_passed=True,
    )
    w1.publish_trip(trip1)
    day1_bytes_before = day1_path.read_bytes()

    # Rollover to next day: separate workbook created, previous day untouched, no previous-day values copied
    w2 = ExcelWriter(ref_path, day2_path)
    w2.ensure_output_initialized()
    assert day2_path.exists()
    assert day1_path.read_bytes() == day1_bytes_before
    rb_day2 = readback_vehicle_row(day2_path, 3)
    assert rb_day2.from_datetime is None
    assert rb_day2.to_datetime is None
    assert rb_day2.total_km is None
    assert rb_day2.total_diesel is None


def test_same_day_rerun_and_crash_recovery(tmp_path: Path):
    """Stages 3 & 4: Same-day rerun reuses workbook without duplicates; crash recovery flushes pending Excel."""
    from core.business_contract import format_daily_report_filename

    ref_path = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    tmpl = validate_reference_workbook(ref_path)
    master = VehicleMaster.from_reference_workbook(ref_path)
    db = Database(tmp_path / "crash_recovery.db")
    repo = Repository(db)

    report_date = date(2026, 12, 18)
    out_path = tmp_path / format_daily_report_filename(report_date)
    writer = ExcelWriter(ref_path, out_path)

    run1 = repo.create_run(report_date, tmpl.sha256, str(out_path), master.vehicles)
    t1_out = datetime(2026, 12, 17, 14, 0, tzinfo=IST)
    t1_in = datetime(2026, 12, 18, 8, 0, tzinfo=IST)
    trip1 = TripRecord(
        trip_id=TripRecord.build_trip_id("KA32AC5208", t1_out, t1_in),
        vehicle_registration="KA32AC5208",
        reporting_date=report_date,
        gate_out_time=t1_out,
        gate_in_time=t1_in,
        duration_seconds=(t1_in - t1_out).total_seconds(),
        duration_hours=18.0,
        total_km=420.0,
        total_diesel_litres=130.5,
        excel_row=3,
        reconciliation_passed=True,
    )
    # Truck 1 committed to DB and Excel
    repo.save_completed_trip_and_queue_excel(run1, trip1)
    row1 = writer.publish_trip(trip1)
    repo.mark_excel_committed(trip1.trip_id, row1)

    # Truck 2 committed to DB, then simulated crash BEFORE Excel publish
    t2_out = datetime(2026, 12, 17, 16, 0, tzinfo=IST)
    t2_in = datetime(2026, 12, 18, 9, 0, tzinfo=IST)
    trip2 = TripRecord(
        trip_id=TripRecord.build_trip_id("KA32AC5520", t2_out, t2_in),
        vehicle_registration="KA32AC5520",
        reporting_date=report_date,
        gate_out_time=t2_out,
        gate_in_time=t2_in,
        duration_seconds=(t2_in - t2_out).total_seconds(),
        duration_hours=17.0,
        total_km=395.0,
        total_diesel_litres=121.0,
        excel_row=4,
        reconciliation_passed=True,
    )
    repo.save_completed_trip_and_queue_excel(run1, trip2)

    # Restart / same-day rerun: flush pending Excel publications
    pending = repo.get_pending_excel_publications()
    assert len(pending) == 1
    assert pending[0].vehicle_registration == "KA32AC5520"
    row2 = writer.publish_trip(pending[0])
    repo.mark_excel_committed(pending[0].trip_id, row2)

    # Same-day rerun attempting to re-insert trip1 must be prevented
    assert repo.save_completed_trip_and_queue_excel(run1, trip1) is False
    # Both trucks must be present in the same daily workbook
    rb1 = readback_vehicle_row(out_path, 3)
    rb2 = readback_vehicle_row(out_path, 4)
    assert rb1.registration == "KA32AC5208" and rb1.total_km == 420.0
    assert rb2.registration == "KA32AC5520" and rb2.total_km == 395.0


def test_report_level_publication_idempotency_across_reports(tmp_path: Path):
    """Existing DB trip published to an earlier workbook must still queue for a new daily report."""
    from core.business_contract import format_daily_report_filename

    ref_path = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    tmpl = validate_reference_workbook(ref_path)
    master = VehicleMaster.from_reference_workbook(ref_path)
    db = Database(tmp_path / "report_pub_test.db")
    repo = Repository(db)

    day1 = date(2026, 12, 17)
    day2 = date(2026, 12, 18)
    out1 = tmp_path / format_daily_report_filename(day1)
    out2 = tmp_path / format_daily_report_filename(day2)

    run1 = repo.create_run(day1, tmpl.sha256, str(out1), master.vehicles)
    t_out = datetime(2026, 12, 15, 13, 37, tzinfo=IST)
    t_in = datetime(2026, 12, 17, 11, 0, tzinfo=IST)
    trip = TripRecord(
        trip_id=TripRecord.build_trip_id("KA32AC5523", t_out, t_in),
        vehicle_registration="KA32AC5523",
        reporting_date=day1,
        gate_out_time=t_out,
        gate_in_time=t_in,
        duration_seconds=(t_in - t_out).total_seconds(),
        duration_hours=45.3833,
        total_km=686.3,
        total_diesel_litres=203.5,
        excel_row=12,
        reconciliation_passed=True,
    )
    # Publish to day1 report
    assert repo.save_completed_trip_and_queue_excel(run1, trip, report_date=day1, report_path=str(out1)) is True
    w1 = ExcelWriter(ref_path, out1)
    row1 = w1.publish_trip(trip)
    repo.mark_excel_committed(trip.trip_id, row1)
    repo.record_report_publication(day1, str(out1), trip.trip_id, trip.vehicle_registration, row1)

    # Same-day rerun on day1 must NOT re-queue
    assert repo.save_completed_trip_and_queue_excel(run1, trip, report_date=day1, report_path=str(out1)) is False

    # New report on day2 (trip missing from out2) MUST queue for out2
    run2 = repo.create_run(day2, tmpl.sha256, str(out2), master.vehicles)
    assert repo.save_completed_trip_and_queue_excel(run2, trip, report_date=day2, report_path=str(out2)) is True
    assert len(repo.get_pending_excel_publications()) == 1
