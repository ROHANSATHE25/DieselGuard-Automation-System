"""Unit tests covering vehicle master, reporting windows, gate state machine, trip pairing, and fuel validation."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl
import pytest

from core.business_contract import (
    IST,
    PROTECTED_GATE_IN_LAT,
    PROTECTED_GATE_IN_LON,
    PROTECTED_GATE_OUT_LAT,
    PROTECTED_GATE_OUT_LON,
    GateState,
    MovementPoint,
    ProcessingStatus,
    TripSummaryMetrics,
    get_project_root,
    load_gate_config,
)
from core.fuel_validator import validate_cumulative_counter_delta, validate_trip_metrics
from core.gate_detector import GateDetector
from core.reporting_window import build_source_window
from core.trip_calculator import TripCalculationError, calculate_trip_duration
from core.trip_pairing import pair_gate_events
from core.vehicle_master import VehicleMaster, VehicleMasterError


def _pt(reg: str, dt: datetime, lat: float, lon: float) -> MovementPoint:
    return MovementPoint(vehicle_registration=reg, timestamp=dt, latitude=lat, longitude=lon)


def test_vehicle_master_loads_58_approved_vehicles():
    ref = get_project_root() / "reference" / "TRACKING DIESEL.xlsx"
    master = VehicleMaster.from_reference_workbook(ref)
    assert len(master) == 58
    assert master.is_approved("KA32AC5208")
    assert master.is_approved(" ka32 ac 5208 ")
    assert not master.is_approved("MH12AB9999")
    assert master.verify_exact_identity("KA32AC5208", "KA32AC5208", "KA32AC5208", "KA32AC5208")
    assert not master.verify_exact_identity("KA32AC5208", "KA32AC5520")


def test_vehicle_master_detects_duplicates(tmp_path: Path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DISEL TRACKING"
    ws["B3"] = "KA32AC5208"
    ws["B4"] = "KA32AC5208"
    p = tmp_path / "dup.xlsx"
    wb.save(p)
    with pytest.raises(VehicleMasterError, match="Duplicate"):
        VehicleMaster.from_reference_workbook(p)


def test_reporting_window_rollovers_and_leap_year():
    # Month-end & leap year (2028-03-01 looking back 7 days crosses Feb 29)
    win_leap = build_source_window(date(2028, 3, 1), lookback_days=7)
    assert win_leap.start_time.date() == date(2028, 2, 23)
    assert win_leap.end_time.date() == date(2028, 3, 1)

    # Year-end crossing (2027-01-02 looking back 7 days crosses 2026-12-31)
    win_year = build_source_window(date(2027, 1, 2), lookback_days=7)
    assert win_year.start_time.year == 2026
    assert win_year.end_time.year == 2027


def test_gate_detector_normal_and_multiday_trip():
    cfg = load_gate_config()
    det = GateDetector(cfg)
    t0 = datetime(2026, 12, 11, 14, 50, tzinfo=IST)
    pts = [
        _pt("KA32AC5061", t0, PROTECTED_GATE_OUT_LAT, PROTECTED_GATE_OUT_LON),
        _pt("KA32AC5061", t0 + timedelta(minutes=8), PROTECTED_GATE_OUT_LAT, PROTECTED_GATE_OUT_LON),
        _pt("KA32AC5061", t0 + timedelta(minutes=15), 17.1250, 77.1257),  # > 500m away
        _pt("KA32AC5061", t0 + timedelta(days=2), 17.2500, 77.2000),  # > 15km delivery
        _pt("KA32AC5061", t0 + timedelta(days=4, hours=21), PROTECTED_GATE_IN_LAT, PROTECTED_GATE_IN_LON),
    ]
    res = det.detect(pts)
    assert res.final_state == GateState.TRIP_COMPLETED
    assert len(res.gate_events) == 2
    assert res.gate_events[0].event_type == "GATE_OUT"
    assert res.gate_events[1].event_type == "GATE_IN"
    pairing = pair_gate_events(res.gate_events)
    assert len(pairing.completed_cycles) == 1
    dur = calculate_trip_duration(pairing.completed_cycles[0].gate_out_time, pairing.completed_cycles[0].gate_in_time)
    assert dur.duration_hours > 100.0


def test_gate_detector_gps_drift_and_no_trip():
    cfg = load_gate_config()
    det = GateDetector(cfg)
    t0 = datetime(2026, 12, 16, 8, 0, tzinfo=IST)
    # Vehicle stays near plant (< 100m), never departs > 300m or delivers > 5km
    pts = [
        _pt("KA32AC5537", t0 + timedelta(minutes=i * 10), PROTECTED_GATE_OUT_LAT + 0.0001, PROTECTED_GATE_OUT_LON)
        for i in range(6)
    ]
    res = det.detect(pts)
    assert len(res.gate_events) == 0


def test_gate_detector_open_trip_and_out_of_order():
    cfg = load_gate_config()
    det = GateDetector(cfg)
    t0 = datetime(2026, 12, 16, 6, 0, tzinfo=IST)
    pts = [
        _pt("KA32AC5208", t0 + timedelta(hours=3), 17.2200, 77.2000),  # out of order
        _pt("KA32AC5208", t0, PROTECTED_GATE_OUT_LAT, PROTECTED_GATE_OUT_LON),
        _pt("KA32AC5208", t0 + timedelta(minutes=15), 17.1300, 77.1257),
    ]
    res = det.detect(pts)
    assert res.final_state == GateState.TRIP_OPEN
    assert res.open_trip is not None


def test_fuel_validator_rejects_missing_negative_and_resets():
    t0 = datetime(2026, 12, 16, 6, 0, tzinfo=IST)
    t1 = datetime(2026, 12, 16, 18, 0, tzinfo=IST)

    # Missing diesel -> INCOMPLETE_FUEL_EVIDENCE
    res_missing = validate_trip_metrics(
        TripSummaryMetrics(vehicle_registration="KA32AC5208", interval_start=t0, interval_end=t1, total_km=250.0, total_diesel_litres=None)
    )
    assert not res_missing.valid
    assert res_missing.status == ProcessingStatus.INCOMPLETE_FUEL_EVIDENCE

    # Negative diesel -> rejected
    res_neg = validate_trip_metrics(
        TripSummaryMetrics(vehicle_registration="KA32AC5208", interval_start=t0, interval_end=t1, total_km=250.0, total_diesel_litres=-12.0)
    )
    assert not res_neg.valid

    # Counter reset -> rejected
    delta, err = validate_cumulative_counter_delta(500.0, 120.0, "fuel")
    assert delta is None and "reset" in (err or "").lower()

    # Invalid duration end <= start
    with pytest.raises(TripCalculationError):
        calculate_trip_duration(t1, t0)
