"""Transactional repository for runs, vehicles, trips, and Excel publication queue."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any, Optional

from core.business_contract import (
    IST,
    GateEvent,
    OpenTripRecord,
    ProcessingStatus,
    TripRecord,
)
from core.vehicle_master import ApprovedVehicle
from storage.database import Database


def _now_iso() -> str:
    return datetime.now(IST).isoformat()


class Repository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def sync_approved_vehicles(self, vehicles: list[ApprovedVehicle]) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            for v in vehicles:
                conn.execute(
                    """
                    INSERT INTO approved_vehicles (registration, order_index, excel_row, destination, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(registration) DO UPDATE SET
                        order_index = excluded.order_index,
                        excel_row = excluded.excel_row,
                        destination = excluded.destination,
                        updated_at = excluded.updated_at
                    """,
                    (v.registration, v.order_index, v.excel_row, v.destination, now),
                )

    def create_run(
        self,
        reporting_date: date,
        reference_sha256: str,
        output_path: str,
        vehicles: list[ApprovedVehicle],
        run_id: Optional[str] = None,
    ) -> str:
        rid = run_id or f"RUN_{reporting_date.isoformat()}_{uuid.uuid4().hex[:8]}"
        now = _now_iso()
        self.sync_approved_vehicles(vehicles)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO production_runs
                (run_id, reporting_date, started_at, status, reference_sha256, output_path, approved_vehicle_count)
                VALUES (?, ?, ?, 'RUNNING', ?, ?, ?)
                """,
                (rid, reporting_date.isoformat(), now, reference_sha256, output_path, len(vehicles)),
            )
            for v in vehicles:
                conn.execute(
                    """
                    INSERT INTO vehicle_states (run_id, registration, status, stage, attempts, updated_at)
                    VALUES (?, ?, ?, 'PENDING', 0, ?)
                    """,
                    (rid, v.registration, ProcessingStatus.PENDING.value, now),
                )
        return rid

    def finish_run(self, run_id: str, status: str, notes: str = "") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE production_runs SET finished_at = ?, status = ?, notes = ? WHERE run_id = ?",
                (_now_iso(), status, notes, run_id),
            )

    def get_latest_run(self) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM production_runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def update_vehicle_state(
        self,
        run_id: str,
        registration: str,
        status: ProcessingStatus,
        stage: str,
        last_error: Optional[str] = None,
        increment_attempts: bool = False,
        movement_point_count: Optional[int] = None,
    ) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            if increment_attempts:
                conn.execute(
                    """
                    UPDATE vehicle_states
                    SET status = ?, stage = ?, attempts = attempts + 1, last_error = ?, updated_at = ?
                    WHERE run_id = ? AND registration = ?
                    """,
                    (status.value, stage, last_error, now, run_id, registration),
                )
            else:
                conn.execute(
                    """
                    UPDATE vehicle_states
                    SET status = ?, stage = ?, last_error = ?, updated_at = ?
                    WHERE run_id = ? AND registration = ?
                    """,
                    (status.value, stage, last_error, now, run_id, registration),
                )
            if movement_point_count is not None:
                conn.execute(
                    "UPDATE vehicle_states SET movement_point_count = ? WHERE run_id = ? AND registration = ?",
                    (movement_point_count, run_id, registration),
                )

    def get_vehicle_states(self, run_id: str) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT vs.*, av.order_index, av.excel_row
                FROM vehicle_states vs
                JOIN approved_vehicles av ON vs.registration = av.registration
                WHERE vs.run_id = ?
                ORDER BY av.order_index ASC
                """,
                (run_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def save_gate_events(self, run_id: str, events: list[GateEvent]) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            for ev in events:
                conn.execute(
                    """
                    INSERT INTO gate_events
                    (run_id, registration, event_type, event_timestamp, latitude, longitude,
                     distance_m, uncertainty_seconds, confidence, evidence_summary, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        ev.vehicle_registration,
                        ev.event_type,
                        ev.timestamp.astimezone(IST).isoformat(),
                        ev.latitude,
                        ev.longitude,
                        ev.distance_to_gate_m,
                        ev.uncertainty_seconds,
                        ev.confidence,
                        ev.evidence_summary,
                        now,
                    ),
                )

    def upsert_open_trip(self, run_id: str, open_trip: OpenTripRecord) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO open_trips
                (registration, run_id, gate_out_time, last_seen_time, max_distance_m, source_evidence_ref, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(registration) DO UPDATE SET
                    run_id = excluded.run_id,
                    gate_out_time = excluded.gate_out_time,
                    last_seen_time = excluded.last_seen_time,
                    max_distance_m = excluded.max_distance_m,
                    source_evidence_ref = excluded.source_evidence_ref,
                    updated_at = excluded.updated_at
                """,
                (
                    open_trip.vehicle_registration,
                    run_id,
                    open_trip.gate_out_time.astimezone(IST).isoformat(),
                    open_trip.last_seen_time.astimezone(IST).isoformat(),
                    open_trip.max_distance_m,
                    open_trip.source_evidence_ref,
                    now,
                ),
            )

    def clear_open_trip(self, registration: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM open_trips WHERE registration = ?", (registration,))

    def get_open_trip(self, registration: str) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM open_trips WHERE registration = ?", (registration,)
            ).fetchone()
            return dict(row) if row else None

    def is_trip_published_in_report(self, report_date: date, report_path: str, trip_id: str) -> bool:
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM report_publications
                WHERE report_date = ? AND report_path = ? AND trip_id = ? AND readback_verified = 1
                """,
                (report_date.isoformat(), str(report_path), trip_id),
            ).fetchone()
            return row is not None

    def record_report_publication(
        self,
        report_date: date,
        report_path: str,
        trip_id: str,
        registration: str,
        excel_row: int,
    ) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO report_publications
                (report_date, report_path, trip_id, registration, excel_row, published_at, readback_verified)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(report_date, report_path, trip_id) DO UPDATE SET
                    excel_row = excluded.excel_row,
                    published_at = excluded.published_at,
                    readback_verified = 1
                """,
                (report_date.isoformat(), str(report_path), trip_id, registration, excel_row, now),
            )

    def save_completed_trip_and_queue_excel(
        self,
        run_id: str,
        trip: TripRecord,
        revision_reason: Optional[str] = None,
        report_date: Optional[date] = None,
        report_path: Optional[str] = None,
    ) -> bool:
        """Idempotently persist a completed trip and enqueue it for Excel publication.
        Separates database-level deduplication from report-level publication idempotency.
        Returns True if newly inserted, revised, or queued for a new report; False if already published in target report."""
        now = _now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM completed_trips WHERE trip_id = ?", (trip.trip_id,)
            ).fetchone()
            if existing is not None:
                if (
                    abs(existing["total_km"] - trip.total_km) < 0.01
                    and abs(existing["total_diesel_litres"] - trip.total_diesel_litres) < 0.01
                ):
                    # Check report-level publication idempotency if target report specified
                    if report_date is not None and report_path is not None:
                        pub = conn.execute(
                            """
                            SELECT 1 FROM report_publications
                            WHERE report_date = ? AND report_path = ? AND trip_id = ? AND readback_verified = 1
                            """,
                            (report_date.isoformat(), str(report_path), trip.trip_id),
                        ).fetchone()
                        if pub is None:
                            conn.execute(
                                """
                                INSERT INTO excel_publication_queue
                                (trip_id, run_id, registration, status, attempts, queued_at)
                                VALUES (?, ?, ?, 'PENDING', 0, ?)
                                ON CONFLICT(trip_id) DO UPDATE SET
                                    run_id = excluded.run_id,
                                    status = 'PENDING',
                                    queued_at = excluded.queued_at
                                """,
                                (trip.trip_id, run_id, trip.vehicle_registration, now),
                            )
                            return True
                    return False  # Identical duplicate already published in target report
                # Controlled revision with audit trail
                new_rev = int(existing["revision"]) + 1
                conn.execute(
                    """
                    INSERT INTO trip_revisions (trip_id, revision, previous_json, reason, changed_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (trip.trip_id, new_rev, json.dumps(dict(existing)), revision_reason or "Source update", now),
                )
                conn.execute(
                    """
                    UPDATE completed_trips
                    SET total_km = ?, total_diesel_litres = ?, source_evidence_ref = ?,
                        reconciliation_passed = ?, revision = ?, excel_committed = 0, updated_at = ?
                    WHERE trip_id = ?
                    """,
                    (
                        trip.total_km,
                        trip.total_diesel_litres,
                        trip.source_evidence_ref,
                        int(trip.reconciliation_passed),
                        new_rev,
                        now,
                        trip.trip_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO completed_trips
                    (trip_id, run_id, registration, reporting_date, gate_out_time, gate_in_time,
                     duration_seconds, duration_hours, total_km, total_diesel_litres,
                     source_evidence_ref, excel_row, excel_committed, reconciliation_passed,
                     revision, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?)
                    """,
                    (
                        trip.trip_id,
                        run_id,
                        trip.vehicle_registration,
                        trip.reporting_date.isoformat(),
                        trip.gate_out_time.astimezone(IST).isoformat(),
                        trip.gate_in_time.astimezone(IST).isoformat(),
                        trip.duration_seconds,
                        trip.duration_hours,
                        trip.total_km,
                        trip.total_diesel_litres,
                        trip.source_evidence_ref,
                        trip.excel_row,
                        int(trip.reconciliation_passed),
                        now,
                        now,
                    ),
                )

            # Enqueue for idempotent progressive Excel publication
            conn.execute(
                """
                INSERT INTO excel_publication_queue (trip_id, run_id, registration, status, attempts, queued_at)
                VALUES (?, ?, ?, 'PENDING', 0, ?)
                ON CONFLICT(trip_id) DO UPDATE SET
                    status = 'PENDING',
                    last_error = NULL,
                    queued_at = excluded.queued_at
                """,
                (trip.trip_id, run_id, trip.vehicle_registration, now),
            )
            return True

    def mark_excel_committed(self, trip_id: str, excel_row: int) -> None:
        now = _now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE completed_trips SET excel_committed = 1, excel_row = ?, updated_at = ? WHERE trip_id = ?",
                (excel_row, now, trip_id),
            )
            conn.execute(
                "UPDATE excel_publication_queue SET status = 'COMMITTED', published_at = ?, last_error = NULL WHERE trip_id = ?",
                (now, trip_id),
            )

    def mark_excel_pending_error(self, trip_id: str, error_msg: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE excel_publication_queue
                SET status = 'PENDING', attempts = attempts + 1, last_error = ?
                WHERE trip_id = ?
                """,
                (error_msg, trip_id),
            )

    def get_pending_excel_publications(self) -> list[TripRecord]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT ct.*
                FROM completed_trips ct
                JOIN excel_publication_queue q ON ct.trip_id = q.trip_id
                WHERE q.status != 'COMMITTED'
                ORDER BY ct.created_at ASC
                """
            ).fetchall()
            return [self._row_to_trip(r) for r in rows]

    def get_completed_trips(self, run_id: Optional[str] = None) -> list[TripRecord]:
        with self.db.transaction() as conn:
            if run_id:
                rows = conn.execute(
                    "SELECT * FROM completed_trips WHERE run_id = ? ORDER BY created_at ASC", (run_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM completed_trips ORDER BY created_at ASC").fetchall()
            return [self._row_to_trip(r) for r in rows]

    def log_error(
        self,
        run_id: str,
        error_code: str,
        message: str,
        registration: Optional[str] = None,
        recovery_action: Optional[str] = None,
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO error_logs (run_id, registration, error_code, message, recovery_action, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, registration, error_code, message, recovery_action, _now_iso()),
            )

    @staticmethod
    def _row_to_trip(row: Any) -> TripRecord:
        return TripRecord(
            trip_id=row["trip_id"],
            vehicle_registration=row["registration"],
            reporting_date=date.fromisoformat(row["reporting_date"]),
            gate_out_time=datetime.fromisoformat(row["gate_out_time"]),
            gate_in_time=datetime.fromisoformat(row["gate_in_time"]),
            duration_seconds=float(row["duration_seconds"]),
            duration_hours=float(row["duration_hours"]),
            total_km=float(row["total_km"]),
            total_diesel_litres=float(row["total_diesel_litres"]),
            source_evidence_ref=row["source_evidence_ref"],
            excel_row=row["excel_row"],
            excel_committed=bool(row["excel_committed"]),
            reconciliation_passed=bool(row["reconciliation_passed"]),
            revision=int(row["revision"]),
        )
