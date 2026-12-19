"""Strict Playwright vehicle selection engine for live Fleet Edge PrimeNG dropdown (Section 9)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

from browser.locator_registry import LocatorRegistry
from core.business_contract import ProcessingStatus
from core.vehicle_master import normalize_registration

logger = logging.getLogger("dieselguard.vehicle_selector")


@dataclass(frozen=True)
class VehicleSelectionResult:
    success: bool
    status: ProcessingStatus
    expected_registration: str
    selected_registration: Optional[str] = None
    internal_vehicle_id: Optional[str] = None
    message: str = ""


class VehicleSelector:
    def __init__(self, locators: LocatorRegistry) -> None:
        self.locators = locators

    def select_vehicle(
        self,
        page: Any,
        expected_registration: str,
        timeout_ms: int = 15000,
        max_attempts: int = 2,
    ) -> VehicleSelectionResult:
        target = normalize_registration(expected_registration)
        last_result: Optional[VehicleSelectionResult] = None

        for attempt in range(1, max(1, max_attempts) + 1):
            try:
                # Ensure Reg. No. toggle is active (not Vin. No.)
                reg_btn = page.get_by_text("Reg. No.", exact=True).first
                if reg_btn.is_visible(timeout=2000):
                    reg_btn.click()

                # First combobox on Playback page is the Vehicle selector
                veh_combo = page.locator("[role='combobox']").first
                veh_combo.wait_for(state="visible", timeout=timeout_ms)

                # Check if already selected
                current_label = normalize_registration(veh_combo.inner_text(timeout=3000))
                if current_label == target:
                    vin = self._extract_vin_from_url(page.url)
                    return VehicleSelectionResult(
                        success=True,
                        status=ProcessingStatus.COMPLETED,
                        expected_registration=target,
                        selected_registration=target,
                        internal_vehicle_id=vin,
                        message="Vehicle already selected and verified.",
                    )

                # Open dropdown and filter using PrimeNG p-select-filter
                veh_combo.click()
                filter_input = page.locator("input.p-select-filter").first
                filter_input.wait_for(state="visible", timeout=6000)
                filter_input.fill("")
                filter_input.fill(target)
                page.wait_for_timeout(1200)

                options = page.locator("li[role='option']")
                count = min(options.count(), 30)
                matched = None
                for i in range(count):
                    txt = normalize_registration(options.nth(i).inner_text(timeout=2000))
                    if txt == target:
                        matched = options.nth(i)
                        break

                if matched is None:
                    page.keyboard.press("Escape")
                    last_result = VehicleSelectionResult(
                        success=False,
                        status=ProcessingStatus.VEHICLE_NOT_FOUND,
                        expected_registration=target,
                        message=f"Exact vehicle option not found in Fleet Edge dropdown for {target}.",
                    )
                    if attempt < max_attempts:
                        page.wait_for_timeout(1500)
                        continue
                    return last_result

                matched.click()
                page.wait_for_timeout(1500)

                # Wait for combobox to re-mount after Angular route transition to new VIN
                veh_combo = page.locator("[role='combobox']").first
                veh_combo.wait_for(state="visible", timeout=timeout_ms)
                actual_label = normalize_registration(veh_combo.inner_text(timeout=5000))
                if actual_label != target:
                    last_result = VehicleSelectionResult(
                        success=False,
                        status=ProcessingStatus.VEHICLE_IDENTITY_MISMATCH,
                        expected_registration=target,
                        selected_registration=actual_label,
                        message=f"Selected label '{actual_label}' != expected '{target}'.",
                    )
                    if attempt < max_attempts:
                        page.wait_for_timeout(1500)
                        continue
                    return last_result

                vin = self._extract_vin_from_url(page.url)
                return VehicleSelectionResult(
                    success=True,
                    status=ProcessingStatus.COMPLETED,
                    expected_registration=target,
                    selected_registration=actual_label,
                    internal_vehicle_id=vin,
                    message=f"Vehicle {target} selected (VIN={vin}).",
                )
            except Exception as exc:
                logger.warning("Vehicle selection attempt %d failed for %s: %s", attempt, target, exc)
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                last_result = VehicleSelectionResult(
                    success=False,
                    status=ProcessingStatus.VEHICLE_SELECTION_TIMEOUT,
                    expected_registration=target,
                    message=str(exc),
                )
                if attempt < max_attempts:
                    page.wait_for_timeout(2000)

        return last_result or VehicleSelectionResult(
            success=False,
            status=ProcessingStatus.VEHICLE_SELECTION_TIMEOUT,
            expected_registration=target,
            message=f"Vehicle selection failed for {target}.",
        )

    @staticmethod
    def _extract_vin_from_url(url: str) -> Optional[str]:
        if "/track-playback/" in url:
            part = url.split("/track-playback/", 1)[1].split("?")[0].strip("/")
            return part or None
        return None
