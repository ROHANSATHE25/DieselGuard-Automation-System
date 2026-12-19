"""Coordinates Fleet Edge Playback vehicle selection, date-time APPLY, and UI response capture."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from browser.navigation import NavigationController
from core.business_contract import IST, MovementPoint, ProcessingStatus, TripSummaryMetrics
from fleet_edge.date_time_selector import DateTimeApplyResult, DateTimeSelector
from fleet_edge.vehicle_selector import VehicleSelectionResult, VehicleSelector

logger = logging.getLogger("dieselguard.playback")


class PlaybackController:
    def __init__(
        self,
        nav: NavigationController,
        vehicle_selector: VehicleSelector,
        date_time_selector: DateTimeSelector,
    ) -> None:
        self.nav = nav
        self.vehicle_selector = vehicle_selector
        self.date_time_selector = date_time_selector

    def acquire_movement_history_7d(
        self,
        page: Any,
        registration: str,
        wait_seconds: float = 15.0,
    ) -> tuple[bool, ProcessingStatus, list[MovementPoint], Optional[str], str]:
        """Select vehicle and load 'Last 7 days' on Playback, capturing authenticated telemetry.
        Attaches response listener BEFORE vehicle selection and waits for actual API confirmation
        so extraction timeouts are never misclassified as VERIFIED_NO_ACTIVITY."""
        self.nav.goto_playback(page)
        raw_points: list[dict[str, Any]] = []
        telemetry_responses: list[str] = []

        def _on_response(resp: Any) -> None:
            if resp.status != 200:
                return
            if "get-telemetry-data-vehicle-tracing" in resp.url:
                try:
                    data = resp.json()
                    pts = data.get("data", [])
                    telemetry_responses.append(resp.url)
                    if isinstance(pts, list):
                        raw_points.extend(pts)
                except Exception:
                    pass

        page.on("response", _on_response)
        try:
            vs: VehicleSelectionResult = self.vehicle_selector.select_vehicle(page, registration)
            if not vs.success:
                return False, vs.status, [], None, vs.message

            expected_vin = vs.internal_vehicle_id
            # Clear any default 'Today' telemetry fired on initial vehicle switch so we capture full 'Last 7 days'
            raw_points.clear()
            telemetry_responses.clear()
            prev_count = 0
            self.date_time_selector.select_preset(page, "Last 7 days")

            # Wait up to wait_seconds for telemetry responses, then wait for 2.5s of quiet so chunked responses finish
            deadline_ms = int(wait_seconds * 1000)
            elapsed = 0
            last_seen_cnt = 0
            quiet_ms = 0
            while elapsed < deadline_ms:
                cur_cnt = len(telemetry_responses)
                if cur_cnt > prev_count:
                    if cur_cnt > last_seen_cnt:
                        last_seen_cnt = cur_cnt
                        quiet_ms = 0
                    else:
                        quiet_ms += 500
                        if quiet_ms >= 2500:
                            break
                page.wait_for_timeout(500)
                elapsed += 500

            # If no fresh response arrived from preset click, check if we got points during switch;
            # if still 0 responses total, force a Custom Date Range APPLY for last 7 days.
            points = self._parse_telemetry_points(raw_points, registration, expected_vin)
            if not telemetry_responses or (not points and len(telemetry_responses) == prev_count):
                from datetime import timedelta
                now_ist = datetime.now(IST)
                start_7d = now_ist - timedelta(days=7)
                prev_count = len(telemetry_responses)
                dt_res = self.date_time_selector.select_and_apply(page, start_7d, now_ist)
                if dt_res.success:
                    elapsed = 0
                    while elapsed < deadline_ms:
                        if len(telemetry_responses) > prev_count:
                            page.wait_for_timeout(1500)
                            break
                        page.wait_for_timeout(500)
                        elapsed += 500
                points = self._parse_telemetry_points(raw_points, registration, expected_vin)
        finally:
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass

        if not telemetry_responses:
            return (
                False,
                ProcessingStatus.SOURCE_UNAVAILABLE,
                [],
                expected_vin,
                "No telemetry API response received from Fleet Edge (timeout/network).",
            )

        points = self._deduplicate_points(points)
        return True, ProcessingStatus.COMPLETED, points, expected_vin, f"Acquired {len(points)} points."

    def acquire_movement_history_segment(
        self,
        page: Any,
        registration: str,
        expected_vin: Optional[str],
        start_time: datetime,
        end_time: datetime,
        wait_seconds: float = 15.0,
    ) -> tuple[bool, list[MovementPoint]]:
        """Fetch an additional historical segment (e.g., days 8-14) for adaptive lookback."""
        raw_points: list[dict[str, Any]] = []
        telemetry_responses: list[str] = []

        def _on_response(resp: Any) -> None:
            if resp.status != 200:
                return
            if "get-telemetry-data-vehicle-tracing" in resp.url:
                try:
                    data = resp.json()
                    pts = data.get("data", [])
                    telemetry_responses.append(resp.url)
                    if isinstance(pts, list):
                        raw_points.extend(pts)
                except Exception:
                    pass

        page.on("response", _on_response)
        try:
            dt_res = self.date_time_selector.select_and_apply(page, start_time, end_time)
            if not dt_res.success:
                return False, []
            deadline_ms = int(wait_seconds * 1000)
            elapsed = 0
            while elapsed < deadline_ms:
                if telemetry_responses:
                    page.wait_for_timeout(1500)
                    break
                page.wait_for_timeout(500)
                elapsed += 500
        finally:
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass

        if not telemetry_responses:
            return False, []
        points = self._deduplicate_points(self._parse_telemetry_points(raw_points, registration, expected_vin))
        return True, points

    @staticmethod
    def _deduplicate_points(points: list[MovementPoint]) -> list[MovementPoint]:
        seen: dict[datetime, MovementPoint] = {}
        for p in points:
            seen[p.timestamp] = p
        return [seen[k] for k in sorted(seen.keys())]

    def extract_exact_interval_metrics(
        self,
        page: Any,
        registration: str,
        expected_vin: Optional[str],
        start_time: datetime,
        end_time: datetime,
        wait_seconds: float = 5.0,
    ) -> tuple[bool, ProcessingStatus, Optional[TripSummaryMetrics], str]:
        """Apply exact Gate OUT -> Gate IN Custom Date Range and capture official KM & Diesel."""
        self.nav.goto_playback(page)
        vs: VehicleSelectionResult = self.vehicle_selector.select_vehicle(page, registration)
        if not vs.success:
            return False, vs.status, None, vs.message

        vin = vs.internal_vehicle_id or expected_vin
        captured_stats: list[dict[str, Any]] = []

        def _on_response(resp: Any) -> None:
            if resp.status != 200:
                return
            if "get-stat-util-data-vehicle-tracing-v1" in resp.url:
                try:
                    data = resp.json()
                    res = data.get("result", [])
                    if isinstance(res, list):
                        captured_stats.extend(res)
                except Exception:
                    pass

        page.on("response", _on_response)
        try:
            dt_res: DateTimeApplyResult = self.date_time_selector.select_and_apply(page, start_time, end_time)
            if not dt_res.success:
                return False, dt_res.status, None, dt_res.message
            page.wait_for_timeout(int(wait_seconds * 1000))
        finally:
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass

        # Find matching stat entry for this VIN
        matched_stat: Optional[dict[str, Any]] = None
        for item in reversed(captured_stats):
            if vin and item.get("vehicleId") and item.get("vehicleId") != vin:
                continue
            matched_stat = item
            break

        if matched_stat is None:
            return False, ProcessingStatus.STALE_SOURCE_RESULT, None, "No official summary stats returned after APPLY."

        km = matched_stat.get("distanceTravelled")
        fuel = matched_stat.get("fuelUsed")

        metrics = TripSummaryMetrics(
            vehicle_registration=registration,
            interval_start=start_time,
            interval_end=end_time,
            total_km=float(km) if km is not None else None,
            total_diesel_litres=float(fuel) if fuel is not None else None,
            source_method="fleet_edge_apply_stat_v1",
            source_precision="minute",
        )
        return True, ProcessingStatus.COMPLETED, metrics, "Official KM and diesel extracted."

    @staticmethod
    def _parse_telemetry_points(
        raw_points: list[dict[str, Any]],
        registration: str,
        expected_vin: Optional[str],
    ) -> list[MovementPoint]:
        parsed: list[MovementPoint] = []
        for item in raw_points:
            if expected_vin and item.get("vehicleId") and item.get("vehicleId") != expected_vin:
                continue
            raw_dt = item.get("eventDateTime")
            lat = item.get("gpsLatitude")
            lon = item.get("gpsLongitude")
            if not raw_dt or lat is None or lon is None:
                continue
            try:
                # Fleet Edge telemetry eventDateTime is UTC without suffix -> convert to IST
                dt = datetime.fromisoformat(str(raw_dt))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc).astimezone(IST)
                else:
                    dt = dt.astimezone(IST)
                parsed.append(
                    MovementPoint(
                        vehicle_registration=registration,
                        timestamp=dt,
                        latitude=float(lat),
                        longitude=float(lon),
                        speed_kmph=float(item["speed"]) if item.get("speed") is not None else None,
                        ignition=bool(item["ignitionOn"]) if item.get("ignitionOn") is not None else None,
                        odometer_km=float(item["odometer"]) if item.get("odometer") is not None else None,
                        internal_vehicle_id=item.get("vehicleId"),
                    )
                )
            except (ValueError, TypeError):
                continue
        return parsed
