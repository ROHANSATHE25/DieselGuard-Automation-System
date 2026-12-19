"""Authoritative 9-Column Locked Production Excel Writer (DieselGuard 2.0 — Sections 7, 9, 10, 11, 25)."""

from __future__ import annotations

import os
import threading
from datetime import date
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from core.business_contract import IST, get_windows_desktop
from core.trip_lifecycle import DailyVehicleRecord, OperationalStatus
from core.vehicle_master import ApprovedVehicle

_MONTH_UPPER = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

# Locked 9-column production schema (A through I)
LOCKED_COLUMNS = [
    ("A", "TRUCK NO", 18),
    ("B", "FROM (DATE TIME)", 20),
    ("C", "TO (DATE TIME)", 20),
    ("D", "TIME (HRS)", 14),
    ("E", "TOTAL TRIP KM", 16),
    ("F", "TOTAL DISEL", 15),
    ("G", "VEHICLE STATUS", 22),
    ("H", "LOADING POINT", 18),
    ("I", "UNLOADING POINT", 22),
]

STATUS_COLORS: dict[OperationalStatus, str] = {
    OperationalStatus.WAIT_FOR_LOADING: "FEF08A",    # Yellow
    OperationalStatus.LOAD_TRANSIT: "BFDBFE",        # Blue
    OperationalStatus.WAIT_FOR_UNLOADING: "FED7AA",  # Orange
    OperationalStatus.UNLOAD_TRANSIT: "E9D5FF",      # Purple
    OperationalStatus.TRIP_COMPLETED: "BBF7D0",      # Green
    OperationalStatus.STATUS_UNVERIFIED: "FECACA",   # Red
}


def format_sheet_date(d: date) -> str:
    return f"{d.day:02d}-{_MONTH_UPPER[d.month - 1]}-{d.year}"


def resolve_historical_workbook_path(from_date: date, to_date: date) -> Path:
    hist_dir = get_windows_desktop() / "DieselGuard Reports" / "Historical Reports"
    hist_dir.mkdir(parents=True, exist_ok=True)
    if from_date.month == to_date.month and from_date.year == to_date.year:
        name = f"TRACKING DIESEL_{from_date.day:02d}_TO_{to_date.day:02d}_{_MONTH_UPPER[to_date.month - 1]}_{to_date.year}.xlsx"
    else:
        name = f"TRACKING DIESEL_{format_sheet_date(from_date)}_TO_{format_sheet_date(to_date)}.xlsx"
    return hist_dir / name


class HistoricalExcelWriter:
    """Single authoritative writer for the locked 9-column (A-I), N-date-sheet production workbook."""

    def __init__(
        self,
        reference_path: Path,
        output_path: Path,
        dates: list[date],
        vehicles: list[ApprovedVehicle],
    ) -> None:
        self.reference_path = reference_path
        self.output_path = output_path
        self.dates = sorted(dates)
        self.vehicles = vehicles
        self._lock = threading.Lock()

    def ensure_initialized(self) -> None:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        if self.output_path.exists():
            return

        wb = openpyxl.Workbook()
        header_fill = PatternFill("solid", fgColor="0B192C")
        sub_fill = PatternFill("solid", fgColor="1E3A5F")
        header_font = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
        body_font = Font(name="Segoe UI", size=10)
        thin = Side(style="thin", color="CBD5E1")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        try:
            for idx, d in enumerate(self.dates):
                ws = wb.active if idx == 0 else wb.create_sheet()
                ws.title = format_sheet_date(d)

                # Row 1 & Row 2 grouped header: TRIP TIME spans B1:D1
                ws.merge_cells("A1:A2")
                ws["A1"] = "TRUCK NO"
                ws.merge_cells("B1:D1")
                ws["B1"] = "TRIP TIME"
                ws["B2"] = "FROM (DATE TIME)"
                ws["C2"] = "TO (DATE TIME)"
                ws["D2"] = "TIME (HRS)"
                ws.merge_cells("E1:E2")
                ws["E1"] = "TOTAL TRIP KM"
                ws.merge_cells("F1:F2")
                ws["F1"] = "TOTAL DISEL"
                ws.merge_cells("G1:G2")
                ws["G1"] = "VEHICLE STATUS"
                ws.merge_cells("H1:H2")
                ws["H1"] = "LOADING POINT"
                ws.merge_cells("I1:I2")
                ws["I1"] = "UNLOADING POINT"

                for r in (1, 2):
                    ws.row_dimensions[r].height = 22
                    for c in range(1, 10):
                        cell = ws.cell(row=r, column=c)
                        cell.fill = sub_fill if (r == 2 and c in (2, 3, 4)) else header_fill
                        cell.font = header_font
                        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                        cell.border = border

                for col_letter, _, width in LOCKED_COLUMNS:
                    ws.column_dimensions[col_letter].width = width

                # Pre-populate all 58 approved vehicles in authoritative order (rows 3..60)
                for r_offset, v in enumerate(self.vehicles):
                    r_num = 3 + r_offset
                    ws.row_dimensions[r_num].height = 20
                    c_a = ws.cell(row=r_num, column=1, value=v.registration)
                    c_a.font = Font(name="Segoe UI", size=10, bold=True)
                    c_a.alignment = Alignment(horizontal="left", vertical="center")
                    for c in range(1, 10):
                        cell = ws.cell(row=r_num, column=c)
                        if c > 1:
                            cell.font = body_font
                        cell.border = border

                ws.freeze_panes = "B3"
                ws.auto_filter.ref = f"A2:I{2 + len(self.vehicles)}"

            temp_path = self.output_path.with_name(f".{self.output_path.stem}.init_{os.getpid()}.xlsx")
            wb.save(temp_path)
            os.replace(temp_path, self.output_path)
        finally:
            wb.close()

    def publish_vehicle_dates(self, records_by_date: dict[date, list[DailyVehicleRecord]]) -> int:
        """Progressively publish a single vehicle's records across all dates atomically."""
        with self._lock:
            self.ensure_initialized()
            temp_path = self.output_path.with_name(f".{self.output_path.stem}.tmp_{os.getpid()}.xlsx")
            wb = openpyxl.load_workbook(self.output_path)
            written = 0
            try:
                for d, recs in records_by_date.items():
                    sname = format_sheet_date(d)
                    if sname not in wb.sheetnames:
                        continue
                    ws = wb[sname]
                    for idx, rec in enumerate(recs):
                        row_num = self._find_or_append_row(ws, rec.vehicle_registration, extra_index=idx)
                        self._write_record_to_row(ws, row_num, rec)
                        written += 1
                    ws.auto_filter.ref = f"A2:I{max(3, ws.max_row)}"
                wb.save(temp_path)
            finally:
                wb.close()

            check_wb = openpyxl.load_workbook(temp_path, read_only=True)
            check_wb.close()
            os.replace(temp_path, self.output_path)
            return written

    @staticmethod
    def _find_or_append_row(ws, registration: str, extra_index: int = 0) -> int:
        reg_norm = registration.strip().upper()
        if extra_index == 0:
            for r in range(3, ws.max_row + 1):
                val = ws.cell(row=r, column=1).value
                if val and str(val).strip().upper() == reg_norm:
                    return r
        new_row = ws.max_row + 1
        ws.cell(row=new_row, column=1, value=reg_norm)
        return new_row

    @staticmethod
    def _write_record_to_row(ws, row: int, rec: DailyVehicleRecord) -> None:
        # Column B: FROM (DATE TIME) — populated for COMPLETED_TRIP and active trips with verified Gate OUT
        c_b = ws.cell(row=row, column=2)
        if rec.from_datetime is not None:
            c_b.value = rec.from_datetime.astimezone(IST).replace(tzinfo=None)
            c_b.number_format = "DD-MM-YYYY HH:MM"
        else:
            c_b.value = None

        # Columns C, D, E, F: populated ONLY for COMPLETED_TRIP; physically None otherwise
        c_c = ws.cell(row=row, column=3)
        c_d = ws.cell(row=row, column=4)
        c_e = ws.cell(row=row, column=5)
        c_f = ws.cell(row=row, column=6)

        if rec.record_type == "COMPLETED_TRIP" and rec.to_datetime is not None:
            c_c.value = rec.to_datetime.astimezone(IST).replace(tzinfo=None)
            c_c.number_format = "DD-MM-YYYY HH:MM"
            c_d.value = round(float(rec.duration_hours), 2) if rec.duration_hours is not None else None
            c_d.number_format = "0.00"
            c_e.value = round(float(rec.total_km), 2) if rec.total_km is not None else None
            c_e.number_format = "0.##"
            c_f.value = round(float(rec.total_diesel_litres), 2) if rec.total_diesel_litres is not None else None
            c_f.number_format = "0.##"
        else:
            c_c.value = None
            c_d.value = None
            c_e.value = None
            c_f.value = None

        # Column G: VEHICLE STATUS (only the 6 approved labels)
        c_g = ws.cell(row=row, column=7, value=rec.vehicle_status.value)
        c_g.fill = PatternFill("solid", fgColor=STATUS_COLORS[rec.vehicle_status])
        c_g.font = Font(name="Segoe UI", size=10, bold=True)
        c_g.alignment = Alignment(horizontal="center", vertical="center")

        # Column H: LOADING POINT (verified only, else None)
        ws.cell(row=row, column=8, value=rec.loading_point if rec.loading_point else None)

        # Column I: UNLOADING POINT (verified only, else None)
        ws.cell(row=row, column=9, value=rec.unloading_point if rec.unloading_point else None)
