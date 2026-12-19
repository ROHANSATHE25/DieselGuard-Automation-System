"""Fleet Edge navigation and state-based loading waits."""

from __future__ import annotations

import logging
from typing import Any

from browser.locator_registry import LocatorRegistry

logger = logging.getLogger("dieselguard.nav")


class NavigationController:
    def __init__(self, locators: LocatorRegistry, playback_url: str, reports_url: str) -> None:
        self.locators = locators
        self.playback_url = playback_url
        self.reports_url = reports_url

    def wait_for_loading_clear(self, page: Any, timeout_ms: int = 20000) -> None:
        for sel in self.locators.get_selectors("summary_metrics", "loading_overlays"):
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=400):
                    loc.wait_for(state="hidden", timeout=timeout_ms)
            except Exception:
                continue

    def goto_playback(self, page: Any) -> None:
        if "/fms/track/track-playback/" not in (page.url or "").lower():
            page.goto(self.playback_url, wait_until="domcontentloaded", timeout=45000)
        page.get_by_text("Date & time:", exact=False).first.wait_for(state="visible", timeout=30000)
        self.wait_for_loading_clear(page)

    def goto_reports(self, page: Any) -> None:
        if "report" not in (page.url or "").lower():
            page.goto(self.reports_url, wait_until="domcontentloaded", timeout=45000)
        self.wait_for_loading_clear(page)
