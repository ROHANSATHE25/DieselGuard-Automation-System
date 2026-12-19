"""Immutable local evidence store for raw Fleet Edge data and screenshots."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from core.business_contract import IST, file_sha256


class EvidenceStore:
    def __init__(self, evidence_dir: Path) -> None:
        self.evidence_dir = evidence_dir
        self.evidence_dir.mkdir(parents=True, exist_ok=True)

    def save_json_evidence(
        self,
        run_id: str,
        registration: str,
        kind: str,
        payload: Any,
    ) -> tuple[Path, str]:
        ts = datetime.now(IST).strftime("%Y%m%d_%H%M%S")
        run_dir = self.evidence_dir / run_id / registration
        run_dir.mkdir(parents=True, exist_ok=True)
        path = run_dir / f"{kind}_{ts}.json"
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return path, file_sha256(path)
