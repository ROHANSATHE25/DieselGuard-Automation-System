"""Authoritative business contract, enums, and typed models for DieselGuard."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator

IST = ZoneInfo("Asia/Kolkata")

# Protected Gate Coordinates (Owner Final Lock)
PROTECTED_GATE_OUT_LAT = 17.12043914472357
PROTECTED_GATE_OUT_LON = 77.12578792282171
PROTECTED_GATE_IN_LAT = 17.12036939427473
PROTECTED_GATE_IN_LON = 77.12637766577495


class ProcessingStatus(str, Enum):
    """Explicit error and completion classifications (Section 22)."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    BROWSER_DISCONNECTED = "BROWSER_DISCONNECTED"
    VEHICLE_NOT_FOUND = "VEHICLE_NOT_FOUND"
    VEHICLE_IDENTITY_MISMATCH = "VEHICLE_IDENTITY_MISMATCH"
    VEHICLE_SELECTION_TIMEOUT = "VEHICLE_SELECTION_TIMEOUT"
    DATE_SELECTION_FAILED = "DATE_SELECTION_FAILED"
    DATE_RANGE_MISMATCH = "DATE_RANGE_MISMATCH"
    APPLY_FAILED = "APPLY_FAILED"
    STALE_SOURCE_RESULT = "STALE_SOURCE_RESULT"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    INCOMPLETE_SOURCE = "INCOMPLETE_SOURCE"
    INVALID_SOURCE_SCHEMA = "INVALID_SOURCE_SCHEMA"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    GATE_EVENT_UNRESOLVED = "GATE_EVENT_UNRESOLVED"
    OPEN_TRIP = "OPEN_TRIP"
    INCOMPLETE_FUEL_EVIDENCE = "INCOMPLETE_FUEL_EVIDENCE"
    CALCULATION_FAILED = "CALCULATION_FAILED"
    RECONCILIATION_FAILED = "RECONCILIATION_FAILED"
    EXCEL_SAVE_PENDING = "EXCEL_SAVE_PENDING"
    EXCEL_SAVE_FAILED = "EXCEL_SAVE_FAILED"
    VERIFIED_NO_ACTIVITY = "VERIFIED_NO_ACTIVITY"
    VERIFIED_NO_COMPLETED_TRIP = "VERIFIED_NO_COMPLETED_TRIP"
    COMPLETED = "COMPLETED"


RECOVERABLE_STATUSES: set[ProcessingStatus] = {
    ProcessingStatus.BROWSER_DISCONNECTED,
    ProcessingStatus.VEHICLE_SELECTION_TIMEOUT,
    ProcessingStatus.DATE_SELECTION_FAILED,
    ProcessingStatus.DATE_RANGE_MISMATCH,
    ProcessingStatus.APPLY_FAILED,
    ProcessingStatus.STALE_SOURCE_RESULT,
    ProcessingStatus.SOURCE_UNAVAILABLE,
    ProcessingStatus.DOWNLOAD_FAILED,
    ProcessingStatus.EXCEL_SAVE_PENDING,
    ProcessingStatus.EXCEL_SAVE_FAILED,
}


class GateState(str, Enum):
    """Explicit trip state machine states (Section 14)."""

    UNKNOWN = "UNKNOWN"
    INSIDE_LOADING_AREA = "INSIDE_LOADING_AREA"
    EXIT_CANDIDATE = "EXIT_CANDIDATE"
    GATE_OUT_CONFIRMED = "GATE_OUT_CONFIRMED"
    TRIP_OPEN = "TRIP_OPEN"
    ENTRY_CANDIDATE = "ENTRY_CANDIDATE"
    GATE_IN_CONFIRMED = "GATE_IN_CONFIRMED"
    TRIP_COMPLETED = "TRIP_COMPLETED"


class CheckpointStage(str, Enum):
    """Required checkpoint stages (Section 21)."""

    VEHICLE_IDENTITY_VERIFIED = "VEHICLE_IDENTITY_VERIFIED"
    SOURCE_ACQUISITION_COMPLETED = "SOURCE_ACQUISITION_COMPLETED"
    SOURCE_COVERAGE_VALIDATED = "SOURCE_COVERAGE_VALIDATED"
    GATE_EVENTS_DETECTED = "GATE_EVENTS_DETECTED"
    TRIP_CALCULATED = "TRIP_CALCULATED"
    BUSINESS_DATA_RECONCILED = "BUSINESS_DATA_RECONCILED"
    DATABASE_COMMITTED = "DATABASE_COMMITTED"
    EXCEL_PUBLICATION_COMPLETED = "EXCEL_PUBLICATION_COMPLETED"


class GatePointConfig(BaseModel):
    latitude: float
    longitude: float
    directional_radius_meters: float = 40.0
    outer_radius_meters: float = 120.0


class GateRulesConfig(BaseModel):
    candidate_radius_meters: float = 2000.0
    departure_confirm_meters: float = 300.0
    delivery_min_distance_meters: float = 5000.0
    debounce_seconds: int = 120
    min_trip_duration_seconds: int = 600
    proximity_alone_is_proof: bool = False
    execution_time_as_gate_timestamp: bool = False


class GateConfig(BaseModel):
    contract_version: str = "2.0.0-owner-lock"
    plant_name: str = "Orient Cement Chittapur"
    geofence_name: str = "CHITTAPUR ORIENT"
    geofence_type: str = "IndependentDirectionalGates"
    timezone: str = "Asia/Kolkata"
    gate_out: GatePointConfig
    gate_in: GatePointConfig
    rules: GateRulesConfig = Field(default_factory=GateRulesConfig)

    def verify_protected_coordinates(self) -> None:
        if abs(self.gate_out.latitude - PROTECTED_GATE_OUT_LAT) > 1e-12 or abs(
            self.gate_out.longitude - PROTECTED_GATE_OUT_LON
        ) > 1e-12:
            raise ValueError("Gate OUT coordinates deviate from protected owner contract.")
        if abs(self.gate_in.latitude - PROTECTED_GATE_IN_LAT) > 1e-12 or abs(
            self.gate_in.longitude - PROTECTED_GATE_IN_LON
        ) > 1e-12:
            raise ValueError("Gate IN coordinates deviate from protected owner contract.")


class MovementPoint(BaseModel):
    vehicle_registration: str
    timestamp: datetime
    latitude: float
    longitude: float
    speed_kmph: Optional[float] = None
    ignition: Optional[bool] = None
    odometer_km: Optional[float] = None
    cumulative_fuel_litres: Optional[float] = None
    internal_vehicle_id: Optional[str] = None
    source_tag: str = "fleet_edge"

    @field_validator("timestamp")
    @classmethod
    def ensure_tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            return v.replace(tzinfo=IST)
        return v.astimezone(IST)

    @field_validator("latitude")
    @classmethod
    def valid_lat(cls, v: float) -> float:
        if not (-90.0 <= v <= 90.0) or v == 0.0:
            raise ValueError(f"Invalid latitude: {v}")
        return v

    @field_validator("longitude")
    @classmethod
    def valid_lon(cls, v: float) -> float:
        if not (-180.0 <= v <= 180.0) or v == 0.0:
            raise ValueError(f"Invalid longitude: {v}")
        return v


class GateEvent(BaseModel):
    vehicle_registration: str
    event_type: str  # "GATE_OUT" or "GATE_IN"
    timestamp: datetime
    latitude: float
    longitude: float
    distance_to_gate_m: float
    uncertainty_seconds: float = 0.0
    confidence: str = "HIGH"
    evidence_summary: str = ""


class TripSummaryMetrics(BaseModel):
    vehicle_registration: str
    interval_start: datetime
    interval_end: datetime
    total_km: Optional[float] = None
    total_diesel_litres: Optional[float] = None
    source_method: str = "fleet_edge_apply"
    source_precision: str = "minute"
    raw_evidence_ref: Optional[str] = None
    verified_zero_km: bool = False
    verified_zero_diesel: bool = False


class TripRecord(BaseModel):
    trip_id: str
    vehicle_registration: str
    reporting_date: date
    gate_out_time: datetime
    gate_in_time: datetime
    duration_seconds: float
    duration_hours: float
    total_km: float
    total_diesel_litres: float
    source_evidence_ref: Optional[str] = None
    excel_row: Optional[int] = None
    excel_committed: bool = False
    reconciliation_passed: bool = False
    revision: int = 1

    @staticmethod
    def build_trip_id(vehicle_registration: str, gate_out_time: datetime, gate_in_time: datetime) -> str:
        raw = f"{vehicle_registration.upper()}|{gate_out_time.astimezone(IST).isoformat()}|{gate_in_time.astimezone(IST).isoformat()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class OpenTripRecord(BaseModel):
    vehicle_registration: str
    gate_out_time: datetime
    last_seen_time: datetime
    max_distance_m: float
    source_evidence_ref: Optional[str] = None


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def get_windows_desktop() -> Path:
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:
        desktop = Path(userprofile) / "Desktop"
        if desktop.exists():
            return desktop
    return Path.home() / "Desktop"


def load_settings(settings_path: Optional[Path] = None) -> dict[str, Any]:
    path = settings_path or (get_project_root() / "config" / "settings.json")
    return json.loads(path.read_text(encoding="utf-8"))


def load_gate_config(gate_config_path: Optional[Path] = None) -> GateConfig:
    path = gate_config_path or (get_project_root() / "config" / "gate_config.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = GateConfig(**data)
    cfg.verify_protected_coordinates()
    return cfg


_MONTH_ABBR = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def format_daily_report_filename(reporting_date: date, prefix: str = "TRACKING DIESEL") -> str:
    """Format exact owner-approved daily filename: TRACKING DIESEL_DDMMMYYYY.xlsx."""
    month_str = _MONTH_ABBR[reporting_date.month - 1]
    return f"{prefix}_{reporting_date.day:02d}{month_str}{reporting_date.year}.xlsx"


def resolve_output_workbook_path(
    settings: Optional[dict[str, Any]] = None,
    reporting_date: Optional[date] = None,
) -> Path:
    cfg = settings or load_settings()
    paths = cfg.get("paths", {})
    report_date = reporting_date or datetime.now(IST).date()
    out_dir = get_windows_desktop() / paths.get("output_dir_name", "DieselGuard Reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = paths.get("output_filename_prefix", "TRACKING DIESEL")
    return out_dir / format_daily_report_filename(report_date, prefix=prefix)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()
