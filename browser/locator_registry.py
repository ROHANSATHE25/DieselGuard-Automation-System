"""Resilient locator registry backed by config/locator_config.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from core.business_contract import get_project_root


class LocatorRegistry:
    def __init__(self, config_path: Optional[Path] = None) -> None:
        path = config_path or (get_project_root() / "config" / "locator_config.json")
        self._data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

    def get_selectors(self, group: str, key: str) -> list[str]:
        return list(self._data.get(group, {}).get(key, []))

    def first_visible(self, page: Any, group: str, key: str, timeout_ms: int = 5000) -> Optional[Any]:
        """Return the first matching visible locator from the configured selector list."""
        selectors = self.get_selectors(group, key)
        per_sel = max(800, timeout_ms // max(1, len(selectors)))
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                loc.wait_for(state="visible", timeout=per_sel)
                return loc
            except Exception:
                continue
        return None
