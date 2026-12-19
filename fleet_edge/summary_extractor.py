"""Extracts actual trip kilometres and actual diesel consumption from Fleet Edge UI (Section 15)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from browser.locator_registry import LocatorRegistry
from core.business_contract import TripSummaryMetrics

NUMBER_RE = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?")


def parse_numeric_text(text: str) -> Optional[float]:
    if not text:
        return None
    m = NUMBER_RE.search(text.replace(",", ""))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


class SummaryExtractor:
    def __init__(self, locators: LocatorRegistry) -> None:
        self.locators = locators

    def extract_summary(
        self,
        page: Any,
        registration: str,
        interval_start: datetime,
        interval_end: datetime,
    ) -> TripSummaryMetrics:
        km_val: Optional[float] = None
        diesel_val: Optional[float] = None

        km_loc = self.locators.first_visible(page, "summary_metrics", "distance_selectors", timeout_ms=5000)
        if km_loc is not None:
            try:
                km_val = parse_numeric_text(km_loc.inner_text(timeout=2000))
            except Exception:
                km_val = None

        fuel_loc = self.locators.first_visible(page, "summary_metrics", "fuel_selectors", timeout_ms=5000)
        if fuel_loc is not None:
            try:
                diesel_val = parse_numeric_text(fuel_loc.inner_text(timeout=2000))
            except Exception:
                diesel_val = None

        return TripSummaryMetrics(
            vehicle_registration=registration,
            interval_start=interval_start,
            interval_end=interval_end,
            total_km=km_val,
            total_diesel_litres=diesel_val,
            source_method="fleet_edge_apply",
            source_precision="minute",
        )
