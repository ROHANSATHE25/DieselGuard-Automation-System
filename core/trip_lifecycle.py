"""Permanent vehicle trip lifecycle state machine & historical date-wise reconstruction (DieselGuard 2.0)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from typing import Optional

from core.business_contract import IST, GateConfig, MovementPoint, TripRecord
from core.gate_detector import haversine_meters

# Verified regional unloading hubs (GPS-based lookup ONLY — zero LR dependency)
VERIFIED_UNLOADING_HUBS: list[tuple[str, float, float, float]] = [
    ("BEED", 18.9891, 75.7564, 15000.0),
    ("ASHTI", 18.8070, 75.1740, 15000.0),
    ("SOLAPUR", 17.6599, 75.9064, 18000.0),
    ("BARSHI", 18.2342, 75.6941, 15000.0),
    ("KURDUWADI", 18.0884, 75.4241, 15000.0),
    ("OSMANABAD", 18.1860, 76.0400, 15000.0),
    ("SANGOLA", 17.4360, 75.1930, 15000.0),
    ("MIRAJ", 16.8270, 74.6500, 15000.0),
    ("PHALTAN", 17.9910, 74.4320, 15000.0),
    ("MHASWAD", 17.6360, 74.7890, 15000.0),
    ("SATARA", 17.6805, 74.0183, 18000.0),
    ("KARAD", 17.2891, 74.1818, 15000.0),
    ("GADHINGLAJ", 16.2280, 74.3490, 15000.0),
    ("KOLHAPUR", 16.7050, 74.2433, 18000.0),
    ("BELGAUM", 15.8497, 74.4977, 20000.0),
    ("PUNE", 18.5204, 73.8567, 25000.0),
    ("NASHIK", 19.9975, 73.7898, 20000.0),
]


def detect_unloading_point_from_gps(
    leg_pts: list[MovementPoint],
    gate_cfg: GateConfig,
    min_dwell_hours: float = 2.0,
) -> Optional[str]:
    """Identify verified unloading hub purely from Fleet Edge GPS using stationary dwell (>=2h within 500m)
    at a hub >=15km from the loading plant (never using farthest point alone)."""
    if len(leg_pts) < 2:
        return None
    # Find points >= 15km from loading plant and check for >= min_dwell_hours stationary cluster
    far_pts = [
        p for p in leg_pts
        if haversine_meters(p.latitude, p.longitude, gate_cfg.gate_out.latitude, gate_cfg.gate_out.longitude) >= 15000.0
    ]
    if len(far_pts) < 2:
        return None

    best_dwell_pt: Optional[MovementPoint] = None
    best_dwell_sec = 0.0
    i = 0
    while i < len(far_pts):
        anchor = far_pts[i]
        j = i + 1
        while j < len(far_pts) and haversine_meters(anchor.latitude, anchor.longitude, far_pts[j].latitude, far_pts[j].longitude) <= 500.0:
            j += 1
        dwell_sec = (far_pts[j - 1].timestamp - anchor.timestamp).total_seconds()
        if dwell_sec > best_dwell_sec:
            best_dwell_sec = dwell_sec
            best_dwell_pt = anchor
        i = max(i + 1, j)

    if best_dwell_pt is None or (best_dwell_sec / 3600.0) < min_dwell_hours:
        return None

    best_name: Optional[str] = None
    best_dist = float("inf")
    for name, lat, lon, radius_m in VERIFIED_UNLOADING_HUBS:
        d = haversine_meters(best_dwell_pt.latitude, best_dwell_pt.longitude, lat, lon)
        if d <= radius_m and d < best_dist:
            best_dist = d
            best_name = name
    return best_name


class OperationalStatus(str, Enum):
    WAIT_FOR_LOADING = "WAIT FOR LOADING"
    LOAD_TRANSIT = "LOAD TRANSIT"
    WAIT_FOR_UNLOADING = "WAIT FOR UNLOADING"
    UNLOAD_TRANSIT = "UNLOAD TRANSIT"
    TRIP_COMPLETED = "TRIP COMPLETED"
    STATUS_UNVERIFIED = "STATUS UNVERIFIED"


@dataclass
class DailyVehicleRecord:
    vehicle_registration: str
    report_date: date
    record_type: str  # "COMPLETED_TRIP" or "DAILY_SNAPSHOT"
    vehicle_status: OperationalStatus
    end_of_day_status: OperationalStatus
    report_cutoff: datetime
    # Business columns (B..F):
    # - For COMPLETED_TRIP: all B..F populated on Gate IN date ONLY
    # - For ACTIVE_TRIP (LOAD TRANSIT / WAIT FOR UNLOADING / UNLOAD TRANSIT):
    #     B (from_datetime) carries original Gate OUT; C..F MUST remain physically None!
    # - For WAIT FOR LOADING / STATUS UNVERIFIED: B..F physically None
    from_datetime: Optional[datetime] = None
    to_datetime: Optional[datetime] = None
    duration_hours: Optional[float] = None
    total_km: Optional[float] = None
    total_diesel_litres: Optional[float] = None
    # H, I
    loading_point: Optional[str] = None
    unloading_point: Optional[str] = None
    # Internal audit-only metadata (NEVER written to main 9-column Excel)
    trip_id: Optional[str] = None
    last_known_location: str = ""
    last_gps_update: Optional[datetime] = None
    audit_reason: str = ""
    technical_status: str = "OK"


def _is_at_loading_plant(pt: MovementPoint, gate_cfg: GateConfig) -> bool:
    d_out = haversine_meters(pt.latitude, pt.longitude, gate_cfg.gate_out.latitude, gate_cfg.gate_out.longitude)
    d_in = haversine_meters(pt.latitude, pt.longitude, gate_cfg.gate_in.latitude, gate_cfg.gate_in.longitude)
    radius = max(gate_cfg.gate_out.outer_radius_meters, gate_cfg.gate_in.outer_radius_meters, 250.0)
    return min(d_out, d_in) <= radius


def resolve_overlapping_trips(
    trips: list[TripRecord],
) -> tuple[list[TripRecord], list[TripRecord]]:
    """Eliminate overlapping physical trip intervals for the same vehicle.
    Prefers tightest non-overlapping physical cycles (e.g., two 690 km trips beat one merged 1,388 km span).
    Returns (accepted_non_overlapping, rejected_overlapping)."""
    if len(trips) <= 1:
        return list(trips), []
    # Sort by duration ascending (tightest single-cycle trips first), then gate_in_time ascending
    ordered = sorted(trips, key=lambda t: (t.duration_seconds, t.gate_in_time))
    accepted: list[TripRecord] = []
    rejected: list[TripRecord] = []
    for cand in ordered:
        overlaps = any(
            cand.gate_out_time < ex.gate_in_time and ex.gate_out_time < cand.gate_in_time
            for ex in accepted
        )
        if overlaps:
            rejected.append(cand)
        else:
            accepted.append(cand)
    accepted.sort(key=lambda t: t.gate_in_time)
    return accepted, rejected


def reconstruct_vehicle_date_records(
    vehicle_registration: str,
    points: list[MovementPoint],
    completed_trips: list[TripRecord],
    gate_cfg: GateConfig,
    dates: list[date],
    extraction_cutoff: datetime,
    loading_point_name: Optional[str] = None,
    technical_status: str = "OK",
) -> dict[date, list[DailyVehicleRecord]]:
    """Reconstruct evidence-backed daily operational snapshots & completed-trip rows for every date.
    Strictly enforces cutoff boundaries (no future-location leakage) and active-trip C-F blank policy."""
    sorted_pts = sorted(points, key=lambda p: p.timestamp)
    sorted_trips = sorted(completed_trips, key=lambda t: t.gate_in_time)
    result: dict[date, list[DailyVehicleRecord]] = {}

    for d in dates:
        cutoff = (
            datetime.combine(d, time(23, 59, 59), tzinfo=IST)
            if d < extraction_cutoff.date()
            else extraction_cutoff
        )

        # Strictly exclude any GPS point recorded after the historical cutoff
        pts_to_cutoff = [p for p in sorted_pts if p.timestamp <= cutoff]
        last_pt = pts_to_cutoff[-1] if pts_to_cutoff else None
        last_loc = f"{last_pt.latitude:.5f}, {last_pt.longitude:.5f}" if last_pt else ""

        # Completed trips whose verified Gate IN date equals d
        trips_on_d = [t for t in sorted_trips if t.gate_in_time.astimezone(IST).date() == d]

        # Active trip spanning cutoff (Gate OUT <= cutoff < Gate IN)
        active_trip = next(
            (t for t in sorted_trips if t.gate_out_time <= cutoff < t.gate_in_time),
            None,
        )

        if last_pt is None and active_trip is None:
            eod_status = OperationalStatus.STATUS_UNVERIFIED
            active_from = None
            reason = f"No GPS telemetry on or before {cutoff.strftime('%d-%b-%Y %H:%M IST')} (tech={technical_status})."
        elif last_pt is not None and _is_at_loading_plant(last_pt, gate_cfg) and active_trip is None:
            eod_status = OperationalStatus.WAIT_FOR_LOADING
            active_from = None
            reason = "Vehicle verified at loading point; awaiting next loading/departure."
        else:
            # Active trip in progress — carry forward original verified Gate OUT timestamp
            active_from = active_trip.gate_out_time if active_trip else None
            if pts_to_cutoff:
                leg_start_idx = 0
                for idx_p in range(len(pts_to_cutoff) - 1, -1, -1):
                    if _is_at_loading_plant(pts_to_cutoff[idx_p], gate_cfg):
                        leg_start_idx = idx_p
                        break
                leg_pts = pts_to_cutoff[leg_start_idx:]
                dists = [
                    haversine_meters(p.latitude, p.longitude, gate_cfg.gate_out.latitude, gate_cfg.gate_out.longitude)
                    for p in leg_pts
                ]
                max_dist = max(dists) if dists else 0.0
                curr_dist = dists[-1] if dists else 0.0

                recent_3h = [p for p in leg_pts if (last_pt.timestamp - p.timestamp).total_seconds() <= 10800]
                recent_span = (
                    max(haversine_meters(p.latitude, p.longitude, last_pt.latitude, last_pt.longitude) for p in recent_3h)
                    if len(recent_3h) >= 2
                    else 0.0
                )
                time_at_spot_hrs = (
                    (last_pt.timestamp - recent_3h[0].timestamp).total_seconds() / 3600.0
                    if len(recent_3h) >= 2
                    else 0.0
                )

                if max_dist >= 5000.0 and curr_dist < (max_dist - 5000.0):
                    eod_status = OperationalStatus.UNLOAD_TRANSIT
                    reason = f"Returning toward loading plant ({curr_dist / 1000.0:.1f} km from plant, peak {max_dist / 1000.0:.1f} km)."
                elif max_dist >= 15000.0 and curr_dist >= 0.85 * max_dist and recent_span <= 400.0 and time_at_spot_hrs >= 2.0:
                    eod_status = OperationalStatus.WAIT_FOR_UNLOADING
                    reason = f"Stationary at destination area ({curr_dist / 1000.0:.1f} km from plant for {time_at_spot_hrs:.1f}h)."
                else:
                    eod_status = OperationalStatus.LOAD_TRANSIT
                    reason = f"Outbound transit ({curr_dist / 1000.0:.1f} km from plant)."
            else:
                eod_status = OperationalStatus.LOAD_TRANSIT
                reason = "Active trip in progress (original Gate OUT preserved; C-F intentionally blank)."

        day_records: list[DailyVehicleRecord] = []
        if trips_on_d:
            for t in trips_on_d:
                trip_pts = [p for p in sorted_pts if t.gate_out_time <= p.timestamp <= t.gate_in_time]
                ul_pt = detect_unloading_point_from_gps(trip_pts, gate_cfg)
                day_records.append(
                    DailyVehicleRecord(
                        vehicle_registration=vehicle_registration,
                        report_date=d,
                        record_type="COMPLETED_TRIP",
                        vehicle_status=OperationalStatus.TRIP_COMPLETED,
                        end_of_day_status=eod_status,
                        report_cutoff=cutoff,
                        from_datetime=t.gate_out_time,
                        to_datetime=t.gate_in_time,
                        duration_hours=round(t.duration_seconds / 3600.0, 2),
                        total_km=round(float(t.total_km), 2),
                        total_diesel_litres=round(float(t.total_diesel_litres), 2),
                        loading_point=loading_point_name,
                        unloading_point=ul_pt,
                        trip_id=t.trip_id,
                        last_known_location=last_loc,
                        last_gps_update=last_pt.timestamp if last_pt else None,
                        audit_reason="Verified completed gate-to-gate trip.",
                        technical_status=technical_status,
                    )
                )
            # If a NEW physical trip also departed on this same date and is active at cutoff,
            # preserve it as a separate active-trip row (C-F physically blank)!
            if active_trip is not None and active_trip.gate_out_time.astimezone(IST).date() == d:
                day_records.append(
                    DailyVehicleRecord(
                        vehicle_registration=vehicle_registration,
                        report_date=d,
                        record_type="DAILY_SNAPSHOT",
                        vehicle_status=eod_status if eod_status != OperationalStatus.WAIT_FOR_LOADING else OperationalStatus.LOAD_TRANSIT,
                        end_of_day_status=eod_status,
                        report_cutoff=cutoff,
                        from_datetime=active_trip.gate_out_time,
                        to_datetime=None,
                        duration_hours=None,
                        total_km=None,
                        total_diesel_litres=None,
                        loading_point=loading_point_name,
                        unloading_point=None,
                        trip_id=active_trip.trip_id,
                        last_known_location=last_loc,
                        last_gps_update=last_pt.timestamp if last_pt else None,
                        audit_reason="Same-day new active trip departed after completed trip.",
                        technical_status=technical_status,
                    )
                )
        else:
            # Active trip or waiting/unverified snapshot — C..F MUST remain physically None
            active_ul = None
            if eod_status in (OperationalStatus.WAIT_FOR_UNLOADING, OperationalStatus.UNLOAD_TRANSIT) and pts_to_cutoff:
                leg_start_idx = 0
                for idx_p in range(len(pts_to_cutoff) - 1, -1, -1):
                    if _is_at_loading_plant(pts_to_cutoff[idx_p], gate_cfg):
                        leg_start_idx = idx_p
                        break
                active_ul = detect_unloading_point_from_gps(pts_to_cutoff[leg_start_idx:], gate_cfg)
            day_records.append(
                DailyVehicleRecord(
                    vehicle_registration=vehicle_registration,
                    report_date=d,
                    record_type="DAILY_SNAPSHOT",
                    vehicle_status=eod_status,
                    end_of_day_status=eod_status,
                    report_cutoff=cutoff,
                    from_datetime=active_from,
                    to_datetime=None,
                    duration_hours=None,
                    total_km=None,
                    total_diesel_litres=None,
                    loading_point=loading_point_name if (active_from is not None or eod_status == OperationalStatus.WAIT_FOR_LOADING) else None,
                    unloading_point=active_ul,
                    last_known_location=last_loc,
                    last_gps_update=last_pt.timestamp if last_pt else None,
                    audit_reason=reason,
                    technical_status=technical_status,
                )
            )
        result[d] = day_records

    return result
