"""Independent source-to-Excel reconciliation engine (Section 23)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from core.business_contract import IST, TripRecord, TripSummaryMetrics


@dataclass
class ReconciliationCheck:
    passed: bool
    discrepancies: list[str] = field(default_factory=list)


def reconcile_trip_against_source(
    trip: TripRecord,
    source_metrics: TripSummaryMetrics,
) -> ReconciliationCheck:
    """Independently verify TripRecord against raw Fleet Edge source metrics."""
    discrepancies: list[str] = []

    if trip.vehicle_registration.upper() != source_metrics.vehicle_registration.upper():
        discrepancies.append(
            f"Vehicle mismatch: trip={trip.vehicle_registration} vs source={source_metrics.vehicle_registration}"
        )

    # Verify timestamps match within source precision (minute-level = 60s, second-level = 1s)
    max_ts_diff = 60.0 if source_metrics.source_precision == "minute" else 1.0
    out_diff = abs((trip.gate_out_time.astimezone(IST) - source_metrics.interval_start.astimezone(IST)).total_seconds())
    in_diff = abs((trip.gate_in_time.astimezone(IST) - source_metrics.interval_end.astimezone(IST)).total_seconds())
    if out_diff > max_ts_diff:
        discrepancies.append(f"Gate OUT interval mismatch: diff={out_diff}s")
    if in_diff > max_ts_diff:
        discrepancies.append(f"Gate IN interval mismatch: diff={in_diff}s")

    # Independent duration recomputation
    expected_sec = (trip.gate_in_time.astimezone(IST) - trip.gate_out_time.astimezone(IST)).total_seconds()
    if abs(expected_sec - trip.duration_seconds) > 1.0:
        discrepancies.append(
            f"Duration mismatch: recorded={trip.duration_seconds}s vs recomputed={expected_sec}s"
        )

    if source_metrics.total_km is None or abs(trip.total_km - source_metrics.total_km) > 0.05:
        discrepancies.append(f"KM mismatch: trip={trip.total_km} vs source={source_metrics.total_km}")

    if source_metrics.total_diesel_litres is None or abs(
        trip.total_diesel_litres - source_metrics.total_diesel_litres
    ) > 0.05:
        discrepancies.append(
            f"Diesel mismatch: trip={trip.total_diesel_litres} vs source={source_metrics.total_diesel_litres}"
        )

    return ReconciliationCheck(passed=len(discrepancies) == 0, discrepancies=discrepancies)


def reconcile_excel_readback(
    trip: TripRecord,
    excel_reg: Optional[str],
    excel_from: Optional[datetime],
    excel_to: Optional[datetime],
    excel_km: Optional[float],
    excel_diesel: Optional[float],
) -> ReconciliationCheck:
    """Independently verify physically reopened Excel cells against TripRecord."""
    discrepancies: list[str] = []

    if not excel_reg or excel_reg.strip().upper() != trip.vehicle_registration.upper():
        discrepancies.append(f"Excel vehicle mismatch: {excel_reg} vs {trip.vehicle_registration}")

    if excel_from is None:
        discrepancies.append("Excel FROM timestamp is empty.")
    else:
        expected_from = trip.gate_out_time.astimezone(IST).replace(tzinfo=None)
        if abs((excel_from - expected_from).total_seconds()) > 60.0:
            discrepancies.append(f"Excel FROM mismatch: {excel_from} vs {expected_from}")

    if excel_to is None:
        discrepancies.append("Excel TO timestamp is empty.")
    else:
        expected_to = trip.gate_in_time.astimezone(IST).replace(tzinfo=None)
        if abs((excel_to - expected_to).total_seconds()) > 60.0:
            discrepancies.append(f"Excel TO mismatch: {excel_to} vs {expected_to}")

    if excel_km is None or abs(float(excel_km) - trip.total_km) > 0.05:
        discrepancies.append(f"Excel KM mismatch: {excel_km} vs {trip.total_km}")

    if excel_diesel is None or abs(float(excel_diesel) - trip.total_diesel_litres) > 0.05:
        discrepancies.append(f"Excel Diesel mismatch: {excel_diesel} vs {trip.total_diesel_litres}")

    return ReconciliationCheck(passed=len(discrepancies) == 0, discrepancies=discrepancies)
