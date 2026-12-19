"""Dynamic approved vehicle master loader and strict identity verifier."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import openpyxl

REGISTRATION_PATTERN = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{3,4}$")


def normalize_registration(raw: str) -> str:
    """Normalize harmless spaces and letter case only. Never alter characters."""
    if raw is None:
        return ""
    return re.sub(r"\s+", "", str(raw)).upper()


def is_valid_registration_format(reg: str) -> bool:
    return bool(REGISTRATION_PATTERN.match(reg))


@dataclass(frozen=True)
class ApprovedVehicle:
    order_index: int
    registration: str
    excel_row: int
    destination: str = "CHITTAPUR"


class VehicleMasterError(ValueError):
    """Raised when the authoritative vehicle master fails validation."""


class VehicleMaster:
    """Authoritative approved vehicle list loaded dynamically from TRACKING DIESEL.xlsx."""

    def __init__(self, vehicles: list[ApprovedVehicle], reference_path: Path) -> None:
        self._vehicles = vehicles
        self._by_reg = {v.registration: v for v in vehicles}
        self.reference_path = reference_path

    @property
    def vehicles(self) -> list[ApprovedVehicle]:
        return list(self._vehicles)

    @property
    def registrations(self) -> list[str]:
        return [v.registration for v in self._vehicles]

    def __len__(self) -> int:
        return len(self._vehicles)

    def is_approved(self, registration: str) -> bool:
        return normalize_registration(registration) in self._by_reg

    def get(self, registration: str) -> Optional[ApprovedVehicle]:
        return self._by_reg.get(normalize_registration(registration))

    def verify_exact_identity(
        self,
        expected_registration: str,
        selected_registration: str,
        playback_registration: Optional[str] = None,
        report_registration: Optional[str] = None,
        expected_internal_id: Optional[str] = None,
        actual_internal_id: Optional[str] = None,
    ) -> bool:
        """Verify all applicable vehicle identities match exactly."""
        exp = normalize_registration(expected_registration)
        if not self.is_approved(exp):
            return False
        if normalize_registration(selected_registration) != exp:
            return False
        if playback_registration is not None and normalize_registration(playback_registration) != exp:
            return False
        if report_registration is not None and normalize_registration(report_registration) != exp:
            return False
        if expected_internal_id and actual_internal_id:
            if str(expected_internal_id).strip() != str(actual_internal_id).strip():
                return False
        return True

    @classmethod
    def from_reference_workbook(cls, reference_path: Path) -> "VehicleMaster":
        if not reference_path.exists():
            raise FileNotFoundError(f"Reference workbook not found: {reference_path}")

        wb = openpyxl.load_workbook(reference_path, data_only=True, read_only=True)
        try:
            target_sheet_name = None
            for name in wb.sheetnames:
                if name.strip().upper() == "DISEL TRACKING":
                    target_sheet_name = name
                    break
            if not target_sheet_name:
                raise VehicleMasterError(
                    f"Required worksheet 'DISEL TRACKING' not found. Found: {wb.sheetnames}"
                )

            ws = wb[target_sheet_name]
            vehicles: list[ApprovedVehicle] = []
            seen: set[str] = set()
            duplicates: list[str] = []
            invalid: list[tuple[int, str]] = []

            for row_idx, row in enumerate(ws.iter_rows(min_row=3, values_only=True), start=3):
                raw_reg = row[1] if len(row) > 1 else None
                raw_dest = row[3] if len(row) > 3 else None
                if raw_reg is None or str(raw_reg).strip() == "":
                    continue
                reg = normalize_registration(str(raw_reg))
                if not is_valid_registration_format(reg):
                    invalid.append((row_idx, str(raw_reg)))
                    continue
                if reg in seen:
                    duplicates.append(reg)
                    continue
                seen.add(reg)
                dest = str(raw_dest).strip() if raw_dest else "CHITTAPUR"
                vehicles.append(
                    ApprovedVehicle(
                        order_index=len(vehicles) + 1,
                        registration=reg,
                        excel_row=row_idx,
                        destination=dest,
                    )
                )

            if duplicates:
                raise VehicleMasterError(f"Duplicate registrations in reference workbook: {duplicates}")
            if invalid:
                raise VehicleMasterError(f"Invalid registration formats in reference workbook: {invalid}")
            if not vehicles:
                raise VehicleMasterError("No approved vehicles found in reference workbook.")

            return cls(vehicles=vehicles, reference_path=reference_path)
        finally:
            wb.close()
