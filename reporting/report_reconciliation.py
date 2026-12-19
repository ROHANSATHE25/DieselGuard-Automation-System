"""Full-fleet report reconciliation and manifest generation (Section 17 & 23)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from core.business_contract import IST, TripRecord, file_sha256
from core.reconciliation import reconcile_excel_readback
from reporting.excel_readback import readback_vehicle_row


@dataclass
class FleetReconciliationReport:
    passed: bool
    workbook_path: str
    workbook_sha256: str
    verified_rows: int = 0
    failed_rows: int = 0
    discrepancies: list[dict[str, Any]] = field(default_factory=list)


def reconcile_workbook_against_trips(
    workbook_path: Path,
    committed_trips: list[TripRecord],
    manifest_output_path: Path | None = None,
) -> FleetReconciliationReport:
    if not workbook_path.exists():
        return FleetReconciliationReport(
            passed=False,
            workbook_path=str(workbook_path),
            workbook_sha256="",
            discrepancies=[{"error": "Output workbook does not exist."}],
        )

    verified = 0
    failed = 0
    discrepancies: list[dict[str, Any]] = []

    for trip in committed_trips:
        if not trip.excel_row:
            failed += 1
            discrepancies.append({"trip_id": trip.trip_id, "error": "Missing excel_row."})
            continue
        rb = readback_vehicle_row(workbook_path, trip.excel_row)
        check = reconcile_excel_readback(
            trip=trip,
            excel_reg=rb.registration,
            excel_from=rb.from_datetime,
            excel_to=rb.to_datetime,
            excel_km=rb.total_km,
            excel_diesel=rb.total_diesel,
        )
        if check.passed:
            verified += 1
        else:
            failed += 1
            discrepancies.append(
                {
                    "trip_id": trip.trip_id,
                    "vehicle": trip.vehicle_registration,
                    "row": trip.excel_row,
                    "discrepancies": check.discrepancies,
                }
            )

    report = FleetReconciliationReport(
        passed=(failed == 0),
        workbook_path=str(workbook_path),
        workbook_sha256=file_sha256(workbook_path),
        verified_rows=verified,
        failed_rows=failed,
        discrepancies=discrepancies,
    )

    if manifest_output_path is not None:
        manifest_output_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_output_path.write_text(
            json.dumps(
                {
                    "generated_at": datetime.now(IST).isoformat(),
                    "passed": report.passed,
                    "workbook_path": report.workbook_path,
                    "workbook_sha256": report.workbook_sha256,
                    "verified_rows": report.verified_rows,
                    "failed_rows": report.failed_rows,
                    "discrepancies": report.discrepancies,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    return report
