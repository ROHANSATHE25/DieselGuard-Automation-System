"""Direction-aware Gate OUT / Gate IN state machine using Haversine geospatial distance."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from core.business_contract import (
    GateConfig,
    GateEvent,
    GateState,
    MovementPoint,
    OpenTripRecord,
)

EARTH_RADIUS_METERS = 6_371_000.0


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in meters."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_METERS * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class GateDetectionResult:
    vehicle_registration: str
    final_state: GateState
    gate_events: list[GateEvent] = field(default_factory=list)
    open_trip: Optional[OpenTripRecord] = None
    points_processed: int = 0
    duplicates_removed: int = 0
    max_gap_seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)


class GateDetector:
    """Explicit direction-aware trip state machine (Sections 13 & 14)."""

    def __init__(self, config: GateConfig, verify_chittapur_lock: bool = True) -> None:
        if verify_chittapur_lock:
            config.verify_protected_coordinates()
        self.config = config

    def _dist_gate_out(self, pt: MovementPoint) -> float:
        return haversine_meters(
            pt.latitude, pt.longitude, self.config.gate_out.latitude, self.config.gate_out.longitude
        )

    def _dist_gate_in(self, pt: MovementPoint) -> float:
        return haversine_meters(
            pt.latitude, pt.longitude, self.config.gate_in.latitude, self.config.gate_in.longitude
        )

    def _dist_plant_center(self, pt: MovementPoint) -> float:
        mid_lat = (self.config.gate_out.latitude + self.config.gate_in.latitude) / 2.0
        mid_lon = (self.config.gate_out.longitude + self.config.gate_in.longitude) / 2.0
        return haversine_meters(pt.latitude, pt.longitude, mid_lat, mid_lon)

    def detect(self, points: list[MovementPoint]) -> GateDetectionResult:
        if not points:
            return GateDetectionResult(
                vehicle_registration="",
                final_state=GateState.UNKNOWN,
                warnings=["No movement points supplied."],
            )

        reg = points[0].vehicle_registration
        # Sort chronologically and deduplicate exact timestamps
        sorted_pts = sorted(points, key=lambda p: p.timestamp)
        deduped: list[MovementPoint] = []
        dups = 0
        for pt in sorted_pts:
            if deduped and pt.timestamp == deduped[-1].timestamp:
                dups += 1
                continue
            deduped.append(pt)

        max_gap = 0.0
        for i in range(1, len(deduped)):
            gap = (deduped[i].timestamp - deduped[i - 1].timestamp).total_seconds()
            if gap > max_gap:
                max_gap = gap

        state = GateState.UNKNOWN
        events: list[GateEvent] = []
        warnings: list[str] = []

        exit_candidate_pt: Optional[MovementPoint] = None
        exit_candidate_dist: float = float("inf")
        exit_prev_ts: Optional[datetime] = None

        active_gate_out: Optional[GateEvent] = None
        max_trip_distance_m: float = 0.0

        entry_candidate_pt: Optional[MovementPoint] = None
        entry_candidate_dist: float = float("inf")
        entry_prev_ts: Optional[datetime] = None

        r_out = self.config.gate_out.outer_radius_meters
        r_in = self.config.gate_in.outer_radius_meters
        depart_confirm = self.config.rules.departure_confirm_meters
        delivery_min = self.config.rules.delivery_min_distance_meters
        debounce_sec = self.config.rules.debounce_seconds
        min_trip_sec = self.config.rules.min_trip_duration_seconds

        for idx, pt in enumerate(deduped):
            d_out = self._dist_gate_out(pt)
            d_in = self._dist_gate_in(pt)
            d_plant = self._dist_plant_center(pt)
            prev_ts = deduped[idx - 1].timestamp if idx > 0 else pt.timestamp

            if state == GateState.UNKNOWN:
                if d_out <= r_out or d_in <= r_in or d_plant <= depart_confirm:
                    state = GateState.INSIDE_LOADING_AREA
                else:
                    # Vehicle is already away from plant; wait until it enters or approaches
                    continue

            if state == GateState.INSIDE_LOADING_AREA:
                if d_out <= r_out:
                    # Potential outbound passage through Gate OUT
                    if exit_candidate_pt is None or d_out <= exit_candidate_dist:
                        exit_candidate_pt = pt
                        exit_candidate_dist = d_out
                        exit_prev_ts = prev_ts
                    state = GateState.EXIT_CANDIDATE
                elif d_plant > depart_confirm:
                    # Left plant without a point directly inside r_out; check if previous point was near Gate OUT
                    if idx > 0 and self._dist_gate_out(deduped[idx - 1]) <= depart_confirm:
                        exit_candidate_pt = deduped[idx - 1]
                        exit_candidate_dist = self._dist_gate_out(deduped[idx - 1])
                        exit_prev_ts = deduped[idx - 2].timestamp if idx > 1 else exit_candidate_pt.timestamp
                        state = GateState.EXIT_CANDIDATE

            if state == GateState.EXIT_CANDIDATE:
                if d_out <= r_out:
                    # Still near Gate OUT: keep latest closest outbound point (excludes loading wait)
                    if d_out <= exit_candidate_dist or (
                        exit_candidate_pt
                        and (pt.timestamp - exit_candidate_pt.timestamp).total_seconds() >= debounce_sec
                    ):
                        exit_candidate_pt = pt
                        exit_candidate_dist = d_out
                        exit_prev_ts = prev_ts
                elif d_plant >= depart_confirm and exit_candidate_pt is not None:
                    # Confirmed departure beyond 300m
                    uncertainty = (
                        (pt.timestamp - exit_candidate_pt.timestamp).total_seconds()
                        if exit_prev_ts
                        else 0.0
                    )
                    ev = GateEvent(
                        vehicle_registration=reg,
                        event_type="GATE_OUT",
                        timestamp=exit_candidate_pt.timestamp,
                        latitude=exit_candidate_pt.latitude,
                        longitude=exit_candidate_pt.longitude,
                        distance_to_gate_m=round(exit_candidate_dist, 2),
                        uncertainty_seconds=round(max(0.0, uncertainty), 1),
                        confidence="HIGH" if exit_candidate_dist <= self.config.gate_out.directional_radius_meters else "MEDIUM",
                        evidence_summary=f"Confirmed outbound departure ({d_plant:.0f}m from plant)",
                    )
                    events.append(ev)
                    active_gate_out = ev
                    max_trip_distance_m = d_plant
                    exit_candidate_pt = None
                    exit_candidate_dist = float("inf")
                    state = GateState.TRIP_OPEN
                elif d_in <= self.config.gate_in.directional_radius_meters and d_plant < depart_confirm:
                    # U-turn / stayed inside plant
                    exit_candidate_pt = None
                    exit_candidate_dist = float("inf")
                    state = GateState.INSIDE_LOADING_AREA

            if state == GateState.TRIP_OPEN:
                if d_plant > max_trip_distance_m:
                    max_trip_distance_m = d_plant

                elapsed = (
                    (pt.timestamp - active_gate_out.timestamp).total_seconds()
                    if active_gate_out
                    else 0.0
                )
                if (
                    d_in <= r_in
                    and max_trip_distance_m >= delivery_min
                    and elapsed >= min_trip_sec
                ):
                    entry_candidate_pt = pt
                    entry_candidate_dist = d_in
                    entry_prev_ts = prev_ts
                    state = GateState.ENTRY_CANDIDATE

            if state == GateState.ENTRY_CANDIDATE:
                if d_in <= r_in and entry_candidate_pt is not None:
                    # Confirm entry on first/closest inbound passage
                    if d_in < entry_candidate_dist:
                        entry_candidate_pt = pt
                        entry_candidate_dist = d_in
                        entry_prev_ts = prev_ts
                    uncertainty = (
                        (entry_candidate_pt.timestamp - entry_prev_ts).total_seconds()
                        if entry_prev_ts
                        else 0.0
                    )
                    ev = GateEvent(
                        vehicle_registration=reg,
                        event_type="GATE_IN",
                        timestamp=entry_candidate_pt.timestamp,
                        latitude=entry_candidate_pt.latitude,
                        longitude=entry_candidate_pt.longitude,
                        distance_to_gate_m=round(entry_candidate_dist, 2),
                        uncertainty_seconds=round(max(0.0, uncertainty), 1),
                        confidence="HIGH" if entry_candidate_dist <= self.config.gate_in.directional_radius_meters else "MEDIUM",
                        evidence_summary=f"Confirmed inbound return after {max_trip_distance_m/1000.0:.2f} km max distance",
                    )
                    events.append(ev)
                    active_gate_out = None
                    max_trip_distance_m = 0.0
                    entry_candidate_pt = None
                    entry_candidate_dist = float("inf")
                    state = GateState.INSIDE_LOADING_AREA
                elif d_plant > depart_confirm:
                    # False approach / drove past gate
                    entry_candidate_pt = None
                    entry_candidate_dist = float("inf")
                    state = GateState.TRIP_OPEN

        open_trip: Optional[OpenTripRecord] = None
        if active_gate_out is not None:
            open_trip = OpenTripRecord(
                vehicle_registration=reg,
                gate_out_time=active_gate_out.timestamp,
                last_seen_time=deduped[-1].timestamp,
                max_distance_m=round(max_trip_distance_m, 2),
            )
            final_state = GateState.TRIP_OPEN
        elif any(e.event_type == "GATE_IN" for e in events):
            final_state = GateState.TRIP_COMPLETED
        else:
            final_state = state

        return GateDetectionResult(
            vehicle_registration=reg,
            final_state=final_state,
            gate_events=events,
            open_trip=open_trip,
            points_processed=len(deduped),
            duplicates_removed=dups,
            max_gap_seconds=round(max_gap, 1),
            warnings=warnings,
        )
