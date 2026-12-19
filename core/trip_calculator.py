"""Exact elapsed trip duration calculation and Excel duration formatting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from core.business_contract import IST


class TripCalculationError(ValueError):
    """Raised when trip duration or timestamps are invalid."""


@dataclass(frozen=True)
class TripDuration:
    duration_seconds: float
    duration_hours: float
    excel_timedelta: timedelta
    formatted_hh_mm: str


def calculate_trip_duration(gate_out_timestamp: datetime, gate_in_timestamp: datetime) -> TripDuration:
    """Calculate elapsed Gate OUT -> Gate IN duration (Section 16)."""
    if gate_out_timestamp.tzinfo is None or gate_in_timestamp.tzinfo is None:
        raise TripCalculationError("Timestamps must be timezone-aware.")

    start = gate_out_timestamp.astimezone(IST)
    end = gate_in_timestamp.astimezone(IST)
    duration_seconds = (end - start).total_seconds()
    if duration_seconds <= 0:
        raise TripCalculationError(
            f"Gate IN ({end.isoformat()}) must be later than Gate OUT ({start.isoformat()})."
        )

    duration_hours = duration_seconds / 3600.0
    total_minutes = int(round(duration_seconds / 60.0))
    hours, minutes = divmod(total_minutes, 60)
    formatted = f"{hours}:{minutes:02d}"

    return TripDuration(
        duration_seconds=duration_seconds,
        duration_hours=round(duration_hours, 4),
        excel_timedelta=timedelta(seconds=duration_seconds),
        formatted_hh_mm=formatted,
    )
