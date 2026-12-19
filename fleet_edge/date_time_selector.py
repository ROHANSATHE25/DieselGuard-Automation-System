"""Automatic date-time picker and APPLY verification engine for live Fleet Edge UI (Section 11)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from browser.locator_registry import LocatorRegistry
from browser.navigation import NavigationController
from core.business_contract import IST, ProcessingStatus

logger = logging.getLogger("dieselguard.date_time_selector")


@dataclass(frozen=True)
class DateTimeApplyResult:
    success: bool
    status: ProcessingStatus
    expected_start: datetime
    expected_end: datetime
    readback_start: str = ""
    readback_end: str = ""
    message: str = ""


class DateTimeSelector:
    def __init__(self, locators: LocatorRegistry, nav: NavigationController) -> None:
        self.locators = locators
        self.nav = nav

    @staticmethod
    def format_date(dt: datetime) -> str:
        return dt.astimezone(IST).strftime("%d/%m/%Y")

    @staticmethod
    def format_time(dt: datetime) -> str:
        return dt.astimezone(IST).strftime("%I:%M %p")

    def _dismiss_open_dialog(self, page: Any) -> None:
        try:
            dialog = page.locator("p-dialog .p-dialog-header-close, .custom-date-dlg button[aria-label='Close'], .p-dialog-close-button").first
            if dialog.is_visible(timeout=500):
                dialog.click()
                page.wait_for_timeout(300)
                return
        except Exception:
            pass
        try:
            if page.locator(".p-dialog-mask").first.is_visible(timeout=400):
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)
        except Exception:
            pass

    def _pick_calendar_date(self, page: Any, target_dt: datetime) -> None:
        """Select a date from the inline PrimeNG calendar inside Custom Date Range."""
        target_month_year = target_dt.strftime("%B %Y")  # e.g. "December 2026"
        target_day = f"{target_dt.day:02d}"

        # Navigate up to 12 months back if needed
        for _ in range(12):
            header_text = page.locator(".custom-date-dlg, p-dialog").first.inner_text(timeout=3000)
            if target_month_year in header_text:
                break
            prev_btn = page.locator(".custom-date-dlg button.p-datepicker-prev, .custom-date-dlg .prev, .custom-date-dlg span:has-text('<'), .custom-date-dlg button:has-text('<')").first
            if prev_btn.is_visible(timeout=1000):
                prev_btn.click()
                page.wait_for_timeout(300)
            else:
                break

        # Click the enabled day cell matching target_day (avoiding disabled/other-month cells)
        day_cells = page.locator(".custom-date-dlg td:not(.p-datepicker-other-month) span:not(.p-disabled), .custom-date-dlg .day:not(.disabled), .custom-date-dlg td span")
        clicked = False
        for i in range(day_cells.count()):
            cell = day_cells.nth(i)
            try:
                if not cell.is_visible(timeout=200):
                    continue
                txt = cell.inner_text(timeout=200).strip()
                if txt == target_day or txt == str(target_dt.day):
                    # Skip faded/disabled cells from adjacent months
                    cls = cell.get_attribute("class") or ""
                    if "disabled" in cls.lower() or "other" in cls.lower():
                        continue
                    cell.click()
                    clicked = True
                    break
            except Exception:
                continue

        if not clicked:
            # Fallback: scope strictly to .day-picker so we never match hour/minute mdc-list-item elements
            day_picker = page.locator(".custom-date-dlg .day-picker")
            if day_picker.count() > 0:
                day_picker.get_by_text(target_day, exact=True).first.click()
            else:
                page.locator(".custom-date-dlg").get_by_text(target_day, exact=True).first.click()
        page.wait_for_timeout(300)

    def select_preset(self, page: Any, preset_label: str = "Last 7 days") -> bool:
        """Select a built-in Date & time preset (e.g. 'Last 7 days')."""
        self._dismiss_open_dialog(page)
        dt_combo = page.locator("[role='combobox']").nth(1)
        dt_combo.wait_for(state="visible", timeout=10000)
        dt_combo.click()
        page.wait_for_timeout(600)
        opt = page.locator("li[role='option']", has_text=preset_label).first
        opt.wait_for(state="visible", timeout=5000)
        opt.click()
        self.nav.wait_for_loading_clear(page, timeout_ms=25000)
        return True

    def select_and_apply(
        self,
        page: Any,
        start_time: datetime,
        end_time: datetime,
        timeout_ms: int = 15000,
    ) -> DateTimeApplyResult:
        start_ist = start_time.astimezone(IST)
        end_ist = end_time.astimezone(IST)
        if end_ist <= start_ist:
            return DateTimeApplyResult(
                success=False,
                status=ProcessingStatus.DATE_SELECTION_FAILED,
                expected_start=start_ist,
                expected_end=end_ist,
                message="End timestamp must be later than start timestamp.",
            )

        start_date_str = self.format_date(start_ist)
        start_time_str = self.format_time(start_ist)
        end_date_str = self.format_date(end_ist)
        end_time_str = self.format_time(end_ist)

        try:
            self._dismiss_open_dialog(page)
            dt_combo = page.locator("[role='combobox']").nth(1)
            dt_combo.wait_for(state="visible", timeout=timeout_ms)

            # Bounded retry in case PrimeNG re-renders the overlay panel on open
            for _attempt in range(3):
                try:
                    dt_combo.click()
                    page.wait_for_timeout(500)
                    custom_opt = page.locator("li[role='option']", has_text="Custom Date Range").first
                    custom_opt.wait_for(state="visible", timeout=4000)
                    custom_opt.click(timeout=5000)
                    page.wait_for_timeout(700)
                    if page.locator("input[placeholder='Select Date']").count() >= 2:
                        break
                except Exception:
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(400)

            date_inputs = page.locator("input[placeholder='Select Date']")
            time_inputs = page.locator("input[placeholder='Select Time']")
            if date_inputs.count() < 2 or time_inputs.count() < 2:
                self._dismiss_open_dialog(page)
                return DateTimeApplyResult(
                    success=False,
                    status=ProcessingStatus.DATE_SELECTION_FAILED,
                    expected_start=start_ist,
                    expected_end=end_ist,
                    message="Custom Date Range inputs not found.",
                )

            # 1. Select Start Date via inline calendar
            date_inputs.nth(0).click()
            page.wait_for_timeout(200)
            self._pick_calendar_date(page, start_ist)

            # 2. Select End Date via inline calendar
            date_inputs.nth(1).click()
            page.wait_for_timeout(200)
            self._pick_calendar_date(page, end_ist)

            # 3. Set Start Time & End Time
            for loc, val in ((time_inputs.nth(0), start_time_str), (time_inputs.nth(1), end_time_str)):
                loc.click()
                page.keyboard.press("Control+A")
                page.keyboard.type(val)
                page.keyboard.press("Enter")
                page.wait_for_timeout(250)

            rb_start = f"{date_inputs.nth(0).input_value().strip()} {time_inputs.nth(0).input_value().strip()}"
            rb_end = f"{date_inputs.nth(1).input_value().strip()} {time_inputs.nth(1).input_value().strip()}"

            if start_date_str not in rb_start or end_date_str not in rb_end:
                self._dismiss_open_dialog(page)
                return DateTimeApplyResult(
                    success=False,
                    status=ProcessingStatus.DATE_RANGE_MISMATCH,
                    expected_start=start_ist,
                    expected_end=end_ist,
                    readback_start=rb_start,
                    readback_end=rb_end,
                    message=f"Readback mismatch: expected {start_date_str}..{end_date_str}, got start='{rb_start}', end='{rb_end}'",
                )

            apply_btn = page.locator("button", has_text="APPLY").first
            apply_btn.wait_for(state="visible", timeout=5000)
            apply_btn.click()
            self.nav.wait_for_loading_clear(page, timeout_ms=30000)

            return DateTimeApplyResult(
                success=True,
                status=ProcessingStatus.COMPLETED,
                expected_start=start_ist,
                expected_end=end_ist,
                readback_start=rb_start,
                readback_end=rb_end,
                message="Custom Date Range applied and refreshed.",
            )
        except Exception as exc:
            logger.exception("Date-time selection failed")
            self._dismiss_open_dialog(page)
            return DateTimeApplyResult(
                success=False,
                status=ProcessingStatus.APPLY_FAILED,
                expected_start=start_ist,
                expected_end=end_ist,
                message=str(exc),
            )
