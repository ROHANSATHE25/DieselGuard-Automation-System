"""Checkpoint and crash-safe resume manager (Section 21)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from core.business_contract import IST, CheckpointStage
from storage.database import Database


class CheckpointManager:
    def __init__(self, db: Database) -> None:
        self.db = db

    def save_checkpoint(
        self,
        run_id: str,
        registration: str,
        stage: CheckpointStage,
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        now = datetime.now(IST).isoformat()
        data = json.dumps(payload or {}, default=str)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO checkpoints (run_id, registration, stage, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id, registration, stage) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (run_id, registration, stage.value, data, now),
            )

    def get_completed_stages(self, run_id: str, registration: str) -> set[CheckpointStage]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT stage FROM checkpoints WHERE run_id = ? AND registration = ?",
                (run_id, registration),
            ).fetchall()
            stages: set[CheckpointStage] = set()
            for r in rows:
                try:
                    stages.add(CheckpointStage(r["stage"]))
                except ValueError:
                    pass
            return stages

    def get_checkpoint_payload(
        self, run_id: str, registration: str, stage: CheckpointStage
    ) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT payload_json FROM checkpoints WHERE run_id = ? AND registration = ? AND stage = ?",
                (run_id, registration, stage.value),
            ).fetchone()
            if row is None:
                return None
            return json.loads(row["payload_json"])
