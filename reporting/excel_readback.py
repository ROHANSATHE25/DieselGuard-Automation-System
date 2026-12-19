"""Physical Excel readback verification (Section 19 & 23)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import openpyxl


@dataclass(frozen=True)
class ExcelRowReadback:
    row_index: int
    registration: Optional[str]
    from_datetime: Optional[datetime]
    to_datetime: Optional[datetime]
    duration: Optional[timedelta]
    total_km: Optional[float]
    total_diesel: Optional[float]


def readback_vehicle_row(workbook_path: Path, row_index: int) -> ExcelRowReadback:
    """Physically reopen the published workbook and read exact saved business cells."""
    wb = openpyxl.load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        sheet_name = None
        for n in wb.sheetnames:
            if n.strip().upper() == "DISEL TRACKING":
                sheet_name = n
                break
        if not sheet_name:
            raise RuntimeError("Worksheet 'DISEL TRACKING' not found during readback.")

        ws = wb[sheet_name]
        row_vals = list(ws.iter_rows(min_row=row_index, max_row=row_index, max_col=10, values_only=True))[0]
        reg = str(row_vals[1]).strip() if row_vals[1] is not None else None
        from_dt = row_vals[5] if isinstance(row_vals[5], datetime) else None
        to_dt = row_vals[6] if isinstance(row_vals[6], datetime) else None
        dur = row_vals[7] if isinstance(row_vals[7], timedelta) else None
        km = float(row_vals[8]) if row_vals[8] is not None else None
        diesel = float(row_vals[9]) if row_vals[9] is not None else None

        return ExcelRowReadback(
            row_index=row_index,
            registration=reg,
            from_datetime=from_dt,
            to_datetime=to_dt,
            duration=dur,
            total_km=km,
            total_diesel=diesel,
        )
    finally:
        wb.close()
