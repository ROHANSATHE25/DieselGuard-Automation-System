"""Pairs confirmed Gate OUT and Gate IN events into non-overlapping trip cycles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from core.business_contract import IST, GateEvent


@dataclass(frozen=True)
class PairedTripCycle:
    vehicle_registration: str
    gate_out: GateEvent
    gate_in: GateEvent
    reporting_date: date

    @property
    def gate_out_time(self) -> datetime:
        return self.gate_out.timestamp.astimezone(IST)

    @property
    def gate_in_time(self) -> datetime:
        return self.gate_in.timestamp.astimezone(IST)


@dataclass
class TripPairingResult:
    completed_cycles: list[PairedTripCycle]
    unpaired_gate_out: Optional[GateEvent]
    orphan_gate_ins: list[GateEvent]


def pair_gate_events(
    events: list[GateEvent],
    reporting_date_filter: Optional[date] = None,
) -> TripPairingResult:
    """Pair each confirmed Gate OUT with the next valid Gate IN for the same vehicle."""
    ordered = sorted(events, key=lambda e: e.timestamp)
    completed: list[PairedTripCycle] = []
    orphan_ins: list[GateEvent] = []
    pending_out: Optional[GateEvent] = None
    last_in_ts: Optional[datetime] = None

    for ev in ordered:
        if ev.event_type == "GATE_OUT":
            if last_in_ts is not None and ev.timestamp <= last_in_ts:
                continue  # Prevent overlapping intervals
            # If a previous Gate OUT was never closed, replace with latest valid departure
            pending_out = ev
        elif ev.event_type == "GATE_IN":
            if pending_out is None:
                orphan_ins.append(ev)
                continue
            if ev.timestamp <= pending_out.timestamp:
                orphan_ins.append(ev)
                continue
            if ev.vehicle_registration != pending_out.vehicle_registration:
                orphan_ins.append(ev)
                continue

            rep_date = ev.timestamp.astimezone(IST).date()
            cycle = PairedTripCycle(
                vehicle_registration=ev.vehicle_registration,
                gate_out=pending_out,
                gate_in=ev,
                reporting_date=rep_date,
            )
            if reporting_date_filter is None or rep_date == reporting_date_filter:
                completed.append(cycle)
            last_in_ts = ev.timestamp
            pending_out = None

    return TripPairingResult(
        completed_cycles=completed,
        unpaired_gate_out=pending_out,
        orphan_gate_ins=orphan_ins,
    )
