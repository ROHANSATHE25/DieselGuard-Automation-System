"""Authoritative progressive Excel writer with atomic replacement and lock handling (Sections 17-19)."""

from __future__ import annotations

import os
import shutil
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Optional

import openpyxl

from core.business_contract import IST, TripRecord


class ExcelLockedError(PermissionError):
    """Raised when the target Excel workbook is open/locked by another process."""


class ExcelWriter:
    """Single authoritative writer for TRACKING DIESEL.xlsx."""

    def __init__(self, reference_path: Path, output_path: Path) -> None:
        if reference_path.resolve() == output_path.resolve():
            raise ValueError("Reference workbook and output workbook MUST be in different directories.")
        self.reference_path = reference_path
        self.output_path = output_path
        self._lock = threading.Lock()

    def ensure_output_initialized(self) -> None:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.output_path.exists():
            shutil.copy2(self.reference_path, self.output_path)

    def publish_trip(
        self,
        trip: TripRecord,
        max_lock_retries: int = 3,
        retry_delay_seconds: float = 1.0,
    ) -> int:
        """Progressively publish a single verified TripRecord into TRACKING DIESEL.xlsx.
        Returns the Excel row number where the trip was written."""
        with self._lock:
            self.ensure_output_initialized()

            last_err: Optional[Exception] = None
            for attempt in range(max(1, max_lock_retries)):
                try:
                    return self._write_atomic(trip)
                except PermissionError as exc:
                    last_err = exc
                    if attempt + 1 < max_lock_retries:
                        time.sleep(retry_delay_seconds)
            raise ExcelLockedError(
                f"Excel workbook is locked and could not be updated: {self.output_path}"
            ) from last_err

    def _write_atomic(self, trip: TripRecord) -> int:
        temp_path = self.output_path.with_name(f".{self.output_path.stem}.tmp_{os.getpid()}.xlsx")
        wb = openpyxl.load_workbook(self.output_path)
        try:
            sheet_name = None
            for n in wb.sheetnames:
                if n.strip().upper() == "DISEL TRACKING":
                    sheet_name = n
                    break
            if not sheet_name:
                raise RuntimeError("Worksheet 'DISEL TRACKING' not found in output workbook.")

            ws = wb[sheet_name]
            target_row = self._find_vehicle_row(ws, trip.vehicle_registration, trip.excel_row)
            if target_row is None:
                raise ValueError(
                    f"Vehicle {trip.vehicle_registration} not found in DISEL TRACKING sheet."
                )

            from_naive = trip.gate_out_time.astimezone(IST).replace(tzinfo=None)
            to_naive = trip.gate_in_time.astimezone(IST).replace(tzinfo=None)
            duration_td = timedelta(seconds=trip.duration_seconds)

            # Write only into verified target business cells (F, G, H, I, J)
            c_from = ws.cell(row=target_row, column=6)
            c_to = ws.cell(row=target_row, column=7)
            c_hrs = ws.cell(row=target_row, column=8)
            c_km = ws.cell(row=target_row, column=9)
            c_diesel = ws.cell(row=target_row, column=10)

            km_val = round(float(trip.total_km), 2)
            diesel_val = round(float(trip.total_diesel_litres), 2)

            # Idempotent check: if exact same trip values are already saved, avoid redundant rewrite
            if (
                c_from.value == from_naive
                and c_to.value == to_naive
                and c_km.value is not None
                and abs(float(c_km.value) - km_val) < 1e-6
                and c_diesel.value is not None
                and abs(float(c_diesel.value) - diesel_val) < 1e-6
            ):
                return target_row

            c_from.value = from_naive
            c_from.number_format = "DD-MM-YYYY HH:MM"

            c_to.value = to_naive
            c_to.number_format = "DD-MM-YYYY HH:MM"

            c_hrs.value = duration_td
            c_hrs.number_format = "[h]:mm"

            c_km.value = km_val
            c_km.number_format = "0.##"

            c_diesel.value = diesel_val
            c_diesel.number_format = "0.##"

            wb.save(temp_path)
        finally:
            wb.close()

        # Validate temporary workbook can be opened cleanly before atomic replace
        check_wb = openpyxl.load_workbook(temp_path, read_only=True)
        check_wb.close()

        try:
            os.replace(temp_path, self.output_path)
        except PermissionError:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass
            raise

        return target_row

    @staticmethod
    def _find_vehicle_row(ws, registration: str, hint_row: Optional[int] = None) -> Optional[int]:
        reg_norm = registration.strip().upper()
        if hint_row and hint_row >= 3:
            val = ws.cell(row=hint_row, column=2).value
            if val and str(val).strip().upper() == reg_norm:
                return hint_row
        for r in range(3, ws.max_row + 1):
            val = ws.cell(row=r, column=2).value
            if val and str(val).strip().upper() == reg_norm:
                return r
        return None
