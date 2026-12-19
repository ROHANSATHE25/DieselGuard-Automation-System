"""Authorized Fleet Edge authentication detector and session-expiry handler (Section 6)."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from browser.locator_registry import LocatorRegistry

logger = logging.getLogger("dieselguard.auth")


class AuthenticationManager:
    def __init__(self, locators: LocatorRegistry, login_url: str, base_url: str) -> None:
        self.locators = locators
        self.login_url = login_url
        self.base_url = base_url

    def is_authenticated(self, page: Any) -> bool:
        """Check whether the current page shows an authenticated Fleet Edge session."""
        url = (page.url or "").lower()
        # Verified live Fleet Edge authenticated routes live under /fms/
        if "/fms/" in url:
            return True

        if "login" in url or "signin" in url:
            # Double check if SPA already rendered authenticated shell
            try:
                if page.get_by_text("SCHEDULE REPORTS", exact=False).first.is_visible(timeout=800):
                    return True
            except Exception:
                pass
            return False

        for text_marker in ("SCHEDULE REPORTS", "Fleet Master", "Date & time:"):
            try:
                if page.get_by_text(text_marker, exact=False).first.is_visible(timeout=800):
                    return True
            except Exception:
                continue
        return False

    def ensure_authenticated(
        self,
        page: Any,
        wait_for_manual_login_seconds: int = 300,
        on_status: Optional[Callable[[str], None]] = None,
        stop_requested: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Navigate to Fleet Edge and verify session. If unauthenticated, wait for owner's manual login."""
        if not page.url or page.url == "about:blank":
            page.goto(self.base_url, wait_until="domcontentloaded")
            # Allow Angular SPA redirect to settle
            for _ in range(10):
                if self.is_authenticated(page):
                    break
                time.sleep(1.0)

        if self.is_authenticated(page):
            logger.info("Existing Fleet Edge session is authenticated (%s).", page.url)
            return True

        logger.info("Fleet Edge authentication required. Opening login page for owner.")
        if on_status:
            on_status("AUTHENTICATION REQUIRED — Please complete authorized Fleet Edge login in the browser.")

        if "login" not in (page.url or "").lower():
            try:
                page.goto(self.login_url, wait_until="domcontentloaded")
            except Exception:
                pass

        deadline = time.monotonic() + wait_for_manual_login_seconds
        while time.monotonic() < deadline:
            if stop_requested and stop_requested():
                return False
            if self.is_authenticated(page):
                logger.info("Owner completed authorized Fleet Edge authentication.")
                if on_status:
                    on_status("Fleet Edge authenticated.")
                return True
            time.sleep(2.0)

        return False
