"""Authoritative runtime state snapshot for the DieselGuard Control Panel."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional


@dataclass
class ApplicationState:
    run_id: Optional[str] = None
    connection_status: str = "DISCONNECTED"
    auth_status: str = "NOT_AUTHENTICATED"
    reporting_date: Optional[date] = None
    approved_vehicle_count: int = 0
    current_vehicle: str = "-"
    current_stage: str = "IDLE"
    vehicles_attempted: int = 0
    vehicles_reconciled: int = 0
    verified_completed_trips: int = 0
    open_trips: int = 0
    verified_no_trip: int = 0
    failed_vehicles: int = 0
    pending_excel_publications: int = 0
    excel_committed_trips: int = 0
    progress_percent: float = 0.0
    elapsed_seconds: float = 0.0
    eta_seconds: Optional[float] = None
    last_excel_update: Optional[datetime] = None
    output_file_path: str = ""
    is_running: bool = False
    is_paused: bool = False
