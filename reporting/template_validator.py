"""Reference workbook validator for TRACKING DIESEL.xlsx (Section 17)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import openpyxl

from core.business_contract import file_sha256


@dataclass(frozen=True)
class TemplateValidationResult:
    valid: bool
    sha256: str
    sheet_names: list[str]
    tracking_sheet_name: str
    vehicle_count: int
    errors: list[str]


def validate_reference_workbook(reference_path: Path) -> TemplateValidationResult:
    if not reference_path.exists():
        return TemplateValidationResult(
            valid=False,
            sha256="",
            sheet_names=[],
            tracking_sheet_name="",
            vehicle_count=0,
            errors=[f"Reference workbook not found: {reference_path}"],
        )

    sha = file_sha256(reference_path)
    errors: list[str] = []
    wb = openpyxl.load_workbook(reference_path, data_only=False)
    try:
        names = list(wb.sheetnames)
        tracking_sheet = None
        for n in names:
            if n.strip().upper() == "DISEL TRACKING":
                tracking_sheet = n
                break
        if not tracking_sheet:
            errors.append(f"Missing 'DISEL TRACKING' worksheet. Found: {names}")
            return TemplateValidationResult(False, sha, names, "", 0, errors)

        ws = wb[tracking_sheet]
        # Verify expected business column headers
        f2 = str(ws["F2"].value or "").strip().upper()
        g2 = str(ws["G2"].value or "").strip().upper()
        h2 = str(ws["H2"].value or "").strip().upper()
        i1 = str(ws["I1"].value or "").strip().upper()
        j1 = str(ws["J1"].value or "").strip().upper()

        if "FROM" not in f2:
            errors.append(f"Unexpected F2 header: {ws['F2'].value!r}")
        if "TO" not in g2:
            errors.append(f"Unexpected G2 header: {ws['G2'].value!r}")
        if "TIME" not in h2:
            errors.append(f"Unexpected H2 header: {ws['H2'].value!r}")
        if "KM" not in i1:
            errors.append(f"Unexpected I1 header: {ws['I1'].value!r}")
        if "DISEL" not in j1 and "DIESEL" not in j1:
            errors.append(f"Unexpected J1 header: {ws['J1'].value!r}")

        vehicle_count = 0
        for row_idx in range(3, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=2).value
            if val is not None and str(val).strip():
                vehicle_count += 1

        if vehicle_count == 0:
            errors.append("No vehicles found in column B of DISEL TRACKING.")

        return TemplateValidationResult(
            valid=len(errors) == 0,
            sha256=sha,
            sheet_names=names,
            tracking_sheet_name=tracking_sheet,
            vehicle_count=vehicle_count,
            errors=errors,
        )
    finally:
        wb.close()
