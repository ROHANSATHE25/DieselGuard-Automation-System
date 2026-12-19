"""Official Fleet Edge report downloader (Section 12)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from browser.locator_registry import LocatorRegistry

logger = logging.getLogger("dieselguard.downloader")


class OfficialReportDownloader:
    def __init__(self, locators: LocatorRegistry, downloads_dir: Path) -> None:
        self.locators = locators
        self.downloads_dir = downloads_dir
        self.downloads_dir.mkdir(parents=True, exist_ok=True)

    def download_current_report(self, page: Any, prefix: str, timeout_ms: int = 30000) -> Optional[Path]:
        export_btn = self.locators.first_visible(
            page, "downloads", "export_button_selectors", timeout_ms=5000
        )
        if export_btn is None:
            return None

        try:
            with page.expect_download(timeout=timeout_ms) as download_info:
                export_btn.click()
            download = download_info.value
            suggested = download.suggested_filename or f"{prefix}_export.csv"
            target = self.downloads_dir / f"{prefix}_{suggested}"
            download.save_as(str(target))
            if not target.exists() or target.stat().st_size == 0:
                logger.warning("Downloaded file is empty: %s", target)
                return None
            return target
        except Exception as exc:
            logger.warning("Official report download failed: %s", exc)
            return None
