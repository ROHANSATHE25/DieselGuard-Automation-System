"""Integration tests for DieselGuard 2.0: Locked 9-column (A-I), 18-sheet Excel, zero LR dependency."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from core.business_contract import (
    IST,
    MovementPoint,
    TripRecord,
    get_project_root,
    load_gate_config,
)
from core.trip_lifecycle import OperationalStatus, reconstruct_vehicle_date_records
from core.vehicle_master import VehicleMaster
from reporting.historical_excel_writer import HistoricalExcelWriter, format_sheet_date


def test_locked_9_column_18_sheet_and_strict_blank_policy(tmp_path: Path):
    ref_path = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    master = VehicleMaster.from_reference_workbook(ref_path)
    gate_cfg = load_gate_config()

    dates = [date(2026, 12, 1) + timedelta(days=i) for i in range(18)]
    out_path = tmp_path / "TRACKING DIESEL_01_TO_18_DEC_2026.xlsx"
    writer = HistoricalExcelWriter(ref_path, out_path, dates, master.vehicles)
    writer.ensure_initialized()

    # 1. Verify exact 18 worksheets and exact 9 columns (A-I) with grouped TRIP TIME header
    wb = openpyxl.load_workbook(out_path, read_only=False)
    try:
        assert wb.sheetnames == [format_sheet_date(d) for d in dates]
        assert len(wb.sheetnames) == 18
        ws = wb["01-DEC-2026"]
        assert ws.max_column == 9
        assert ws["A1"].value == "TRUCK NO"
        assert ws["B1"].value == "TRIP TIME"
        assert ws["B2"].value == "FROM (DATE TIME)"
        assert ws["C2"].value == "TO (DATE TIME)"
        assert ws["D2"].value == "TIME (HRS)"
        assert ws["E1"].value == "TOTAL TRIP KM"
        assert ws["F1"].value == "TOTAL DISEL"
        assert ws["G1"].value == "VEHICLE STATUS"
        assert ws["H1"].value == "LOADING POINT"
        assert ws["I1"].value == "UNLOADING POINT"
    finally:
        wb.close()

    # 2. Multi-day trip: Gate OUT 02-Dec, active on 03-Dec, Gate IN 06-Dec
    t_out = datetime(2026, 12, 2, 14, 0, tzinfo=IST)
    t_in = datetime(2026, 12, 6, 10, 30, tzinfo=IST)
    pts = [
        MovementPoint(vehicle_registration="KA32AC5208", timestamp=datetime(2026, 12, 1, 10, 0, tzinfo=IST), latitude=gate_cfg.gate_out.latitude, longitude=gate_cfg.gate_out.longitude),
        MovementPoint(vehicle_registration="KA32AC5208", timestamp=datetime(2026, 12, 3, 12, 0, tzinfo=IST), latitude=17.5000, longitude=77.5000),
        MovementPoint(vehicle_registration="KA32AC5208", timestamp=t_in, latitude=gate_cfg.gate_in.latitude, longitude=gate_cfg.gate_in.longitude),
    ]
    trip = TripRecord(
        trip_id=TripRecord.build_trip_id("KA32AC5208", t_out, t_in),
        vehicle_registration="KA32AC5208",
        reporting_date=date(2026, 12, 6),
        gate_out_time=t_out,
        gate_in_time=t_in,
        duration_seconds=(t_in - t_out).total_seconds(),
        duration_hours=round((t_in - t_out).total_seconds() / 3600.0, 4),
        total_km=620.5,
        total_diesel_litres=188.4,
        excel_row=3,
        reconciliation_passed=True,
    )

    recs = reconstruct_vehicle_date_records(
        vehicle_registration="KA32AC5208",
        points=pts,
        completed_trips=[trip],
        gate_cfg=gate_cfg,
        dates=dates,
        extraction_cutoff=datetime(2026, 12, 18, 11, 0, tzinfo=IST),
        loading_point_name="CHITTAPUR",
    )

    writer.publish_vehicle_dates(recs)

    wb2 = openpyxl.load_workbook(out_path, data_only=True)
    try:
        # 03-DEC (active trip): FROM carried forward, C-F MUST be physically None
        ws3 = wb2["03-DEC-2026"]
        assert ws3.cell(3, 2).value == datetime(2026, 12, 2, 14, 0)
        assert ws3.cell(3, 3).value is None
        assert ws3.cell(3, 4).value is None
        assert ws3.cell(3, 5).value is None
        assert ws3.cell(3, 6).value is None
        assert ws3.cell(3, 7).value == "LOAD TRANSIT"

        # 06-DEC (completion date): B-F all populated with actual verified values
        ws6 = wb2["06-DEC-2026"]
        assert ws6.cell(3, 2).value == datetime(2026, 12, 2, 14, 0)
        assert ws6.cell(3, 3).value == datetime(2026, 12, 6, 10, 30)
        assert ws6.cell(3, 4).value == 92.5
        assert ws6.cell(3, 5).value == 620.5
        assert ws6.cell(3, 6).value == 188.4
        assert ws6.cell(3, 7).value == "TRIP COMPLETED"
        assert ws6.cell(3, 8).value == "CHITTAPUR"
        assert ws6.cell(3, 9).value is None
    finally:
        wb2.close()


def test_zero_lr_dependency_in_active_project():
    root = get_project_root()
    assert not (root / "core" / "lr_importer.py").exists()
    assert not (root / "reference" / "LRStatusReport.xls").exists()


def test_overlapping_physical_trips_deduplicated():
    from core.trip_lifecycle import resolve_overlapping_trips

    # Reproduces KA32AC4419: spanning 1,388.8 km trip vs two genuine 698.5 + 689.7 km trips
    t1 = TripRecord(
        trip_id="t1", vehicle_registration="KA32AC4419", reporting_date=date(2026, 12, 12),
        gate_out_time=datetime(2026, 12, 11, 3, 33, tzinfo=IST),
        gate_in_time=datetime(2026, 12, 12, 21, 34, tzinfo=IST),
        duration_seconds=151260, duration_hours=42.02, total_km=698.5, total_diesel_litres=183.6,
    )
    t2 = TripRecord(
        trip_id="t2", vehicle_registration="KA32AC4419", reporting_date=date(2026, 12, 15),
        gate_out_time=datetime(2026, 12, 12, 23, 13, tzinfo=IST),
        gate_in_time=datetime(2026, 12, 15, 18, 15, tzinfo=IST),
        duration_seconds=241320, duration_hours=67.03, total_km=689.7, total_diesel_litres=180.1,
    )
    spanning = TripRecord(
        trip_id="span", vehicle_registration="KA32AC4419", reporting_date=date(2026, 12, 15),
        gate_out_time=datetime(2026, 12, 11, 3, 33, tzinfo=IST),
        gate_in_time=datetime(2026, 12, 15, 18, 15, tzinfo=IST),
        duration_seconds=398520, duration_hours=110.70, total_km=1388.8, total_diesel_litres=363.7,
    )
    accepted, rejected = resolve_overlapping_trips([t1, spanning, t2])
    assert [t.trip_id for t in accepted] == ["t1", "t2"]
    assert [t.trip_id for t in rejected] == ["span"]


def test_same_day_completed_trip_plus_new_active_trip_preserved():
    gate_cfg = load_gate_config()
    # Trip 1 completes 05-DEC 10:48; Trip 2 departs same day 05-DEC 12:56 and completes 08-DEC 13:12
    t1 = TripRecord(
        trip_id="t1", vehicle_registration="KA32AC4410", reporting_date=date(2026, 12, 5),
        gate_out_time=datetime(2026, 12, 3, 17, 26, tzinfo=IST),
        gate_in_time=datetime(2026, 12, 5, 10, 48, tzinfo=IST),
        duration_seconds=148920, duration_hours=41.37, total_km=683.8, total_diesel_litres=176.0,
    )
    t2 = TripRecord(
        trip_id="t2", vehicle_registration="KA32AC4410", reporting_date=date(2026, 12, 8),
        gate_out_time=datetime(2026, 12, 5, 12, 56, tzinfo=IST),
        gate_in_time=datetime(2026, 12, 8, 13, 12, tzinfo=IST),
        duration_seconds=260160, duration_hours=72.27, total_km=684.6, total_diesel_litres=186.7,
    )
    recs = reconstruct_vehicle_date_records(
        vehicle_registration="KA32AC4410",
        points=[],
        completed_trips=[t1, t2],
        gate_cfg=gate_cfg,
        dates=[date(2026, 12, 5)],
        extraction_cutoff=datetime(2026, 12, 18, 17, 0, tzinfo=IST),
        loading_point_name="WADI",
    )
    day5 = recs[date(2026, 12, 5)]
    assert len(day5) == 2
    assert day5[0].record_type == "COMPLETED_TRIP" and day5[0].total_km == 683.8 and day5[0].loading_point == "WADI"
    assert day5[1].record_type == "DAILY_SNAPSHOT" and day5[1].from_datetime == t2.gate_out_time and day5[1].total_km is None
