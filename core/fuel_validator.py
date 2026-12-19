"""Strict validation for actual trip KM and actual diesel consumption (Section 15)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.business_contract import ProcessingStatus, TripSummaryMetrics


@dataclass(frozen=True)
class FuelValidationResult:
    valid: bool
    status: ProcessingStatus
    reason: str
    total_km: Optional[float] = None
    total_diesel_litres: Optional[float] = None


def validate_trip_metrics(metrics: TripSummaryMetrics) -> FuelValidationResult:
    """Validate actual gate-to-gate KM and diesel without ever fabricating values."""
    if metrics.interval_end <= metrics.interval_start:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.CALCULATION_FAILED,
            reason="Invalid trip interval: end <= start.",
        )

    if metrics.total_km is None:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.INCOMPLETE_SOURCE,
            reason="Actual trip kilometres not available from Fleet Edge.",
        )

    if metrics.total_km < 0:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.CALCULATION_FAILED,
            reason=f"Negative trip kilometres: {metrics.total_km}",
        )

    if metrics.total_km == 0 and not metrics.verified_zero_km:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.INCOMPLETE_SOURCE,
            reason="Zero trip kilometres without verified zero evidence.",
        )

    if metrics.total_diesel_litres is None:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.INCOMPLETE_FUEL_EVIDENCE,
            reason="Actual diesel consumption not available for exact trip interval.",
        )

    if metrics.total_diesel_litres < 0:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.INCOMPLETE_FUEL_EVIDENCE,
            reason=f"Negative diesel consumption (possible counter reset or refuelling artifact): {metrics.total_diesel_litres}",
        )

    if metrics.total_diesel_litres == 0 and not metrics.verified_zero_diesel:
        return FuelValidationResult(
            valid=False,
            status=ProcessingStatus.INCOMPLETE_FUEL_EVIDENCE,
            reason="Zero diesel consumption without verified zero evidence.",
        )

    return FuelValidationResult(
        valid=True,
        status=ProcessingStatus.COMPLETED,
        reason="Verified actual KM and diesel.",
        total_km=round(metrics.total_km, 2),
        total_diesel_litres=round(metrics.total_diesel_litres, 2),
    )


def validate_cumulative_counter_delta(
    start_value: Optional[float],
    end_value: Optional[float],
    label: str = "counter",
) -> tuple[Optional[float], Optional[str]]:
    """Compute delta from cumulative counters, rejecting resets/discontinuities."""
    if start_value is None or end_value is None:
        return None, f"Missing {label} boundary reading."
    if start_value < 0 or end_value < 0:
        return None, f"Negative {label} reading."
    if end_value < start_value:
        return None, f"{label} reset or discontinuity detected ({start_value} -> {end_value})."
    return round(end_value - start_value, 3), None
