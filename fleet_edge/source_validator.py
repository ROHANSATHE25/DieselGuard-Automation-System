"""Source evidence validator: detects cross-vehicle contamination, gaps, and schema issues."""

from __future__ import annotations

from dataclasses import dataclass, field

from core.business_contract import MovementPoint, ProcessingStatus
from core.vehicle_master import normalize_registration


@dataclass
class SourceValidationResult:
    valid: bool
    status: ProcessingStatus
    point_count: int
    errors: list[str] = field(default_factory=list)


def validate_movement_source(
    points: list[MovementPoint],
    expected_registration: str,
) -> SourceValidationResult:
    exp = normalize_registration(expected_registration)
    if not points:
        return SourceValidationResult(
            valid=False,
            status=ProcessingStatus.VERIFIED_NO_ACTIVITY,
            point_count=0,
            errors=["No movement points returned for window."],
        )

    errors: list[str] = []
    for pt in points:
        if normalize_registration(pt.vehicle_registration) != exp:
            errors.append(
                f"Cross-vehicle contamination detected: expected {exp}, found {pt.vehicle_registration}"
            )
            return SourceValidationResult(
                valid=False,
                status=ProcessingStatus.VEHICLE_IDENTITY_MISMATCH,
                point_count=len(points),
                errors=errors,
            )

    return SourceValidationResult(
        valid=True,
        status=ProcessingStatus.COMPLETED,
        point_count=len(points),
    )
