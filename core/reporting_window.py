"""Automatic reporting date resolution and adaptive source lookback window."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Optional

from core.business_contract import IST


@dataclass(frozen=True)
class SourceWindow:
    reporting_date: date
    start_time: datetime
    end_time: datetime
    lookback_days: int
    chunks: list[tuple[datetime, datetime]]


def resolve_frozen_reporting_date(override_date: Optional[date] = None) -> date:
    """Resolve current local date in Asia/Kolkata and freeze it for the entire run."""
    if override_date is not None:
        return override_date
    return datetime.now(IST).date()


def build_source_window(
    reporting_date: date,
    lookback_days: int = 7,
    max_lookback_days: int = 14,
    max_chunk_days: int = 7,
    open_trip_gate_out: Optional[datetime] = None,
    now_ist: Optional[datetime] = None,
) -> SourceWindow:
    """Compute adaptive source history window with bounded lookback and website chunking."""
    effective_lookback = max(1, min(lookback_days, max_lookback_days))
    current_ist = now_ist.astimezone(IST) if now_ist else datetime.now(IST)

    # End of reporting day (or current time if reporting_date is today)
    end_of_day = datetime.combine(reporting_date, time(23, 59, 59), tzinfo=IST)
    if reporting_date == current_ist.date() and current_ist < end_of_day:
        window_end = current_ist
    else:
        window_end = end_of_day

    default_start = datetime.combine(
        reporting_date - timedelta(days=effective_lookback), time(0, 0, 0), tzinfo=IST
    )

    if open_trip_gate_out is not None:
        gate_out_ist = open_trip_gate_out.astimezone(IST)
        # Include 2 hours buffer before known open-trip Gate OUT, bounded by max_lookback_days
        earliest_allowed = datetime.combine(
            reporting_date - timedelta(days=max_lookback_days), time(0, 0, 0), tzinfo=IST
        )
        window_start = max(earliest_allowed, min(default_start, gate_out_ist - timedelta(hours=2)))
    else:
        window_start = default_start

    # Split into website-supported chunks (e.g., max 7 days per query)
    chunks: list[tuple[datetime, datetime]] = []
    cursor = window_start
    while cursor < window_end:
        chunk_end = min(cursor + timedelta(days=max_chunk_days) - timedelta(seconds=1), window_end)
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(seconds=1)

    return SourceWindow(
        reporting_date=reporting_date,
        start_time=window_start,
        end_time=window_end,
        lookback_days=effective_lookback,
        chunks=chunks,
    )
