"""Dedicated Playwright persistent Chromium session manager (Section 6)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("dieselguard.browser")


class BrowserProfileLockedError(RuntimeError):
    """Raised when the dedicated DieselGuard browser profile is already locked."""


class SessionManager:
    """Manages a dedicated persistent Chromium context exclusively for DieselGuard."""

    def __init__(
        self,
        profile_dir: Path,
        downloads_dir: Path,
        headless: bool = False,
        navigation_timeout_ms: int = 45000,
        action_timeout_ms: int = 20000,
    ) -> None:
        self.profile_dir = profile_dir
        self.downloads_dir = downloads_dir
        self.headless = headless
        self.navigation_timeout_ms = navigation_timeout_ms
        self.action_timeout_ms = action_timeout_ms
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None

    @property
    def is_running(self) -> bool:
        return self._context is not None and self._page is not None

    @property
    def page(self) -> Any:
        if self._page is None:
            raise RuntimeError("Browser session is not started.")
        return self._page

    def _check_profile_lock(self) -> None:
        lock_file = self.profile_dir / "SingletonLock"
        if lock_file.exists():
            logger.warning("Detected existing Chromium SingletonLock in %s", self.profile_dir)

    def start(self) -> Any:
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self._check_profile_lock()

        self._playwright = sync_playwright().start()
        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=self.headless,
                accept_downloads=True,
                downloads_path=str(self.downloads_dir),
                viewport={"width": 1366, "height": 860},
            )
        except Exception as exc:
            self.stop()
            if "SingletonLock" in str(exc) or "already in use" in str(exc).lower():
                raise BrowserProfileLockedError(
                    f"DieselGuard browser profile is locked: {self.profile_dir}"
                ) from exc
            raise

        self._context.set_default_navigation_timeout(self.navigation_timeout_ms)
        self._context.set_default_timeout(self.action_timeout_ms)
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        logger.info("Started dedicated DieselGuard Chromium persistent session.")
        return self._page

    def stop(self) -> None:
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        self._page = None
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        logger.info("Stopped DieselGuard Chromium session.")
