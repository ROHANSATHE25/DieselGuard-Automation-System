"""Dedicated SQLite database engine with WAL mode, foreign keys, and schema migrations."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 1

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approved_vehicles (
    registration TEXT PRIMARY KEY,
    order_index INTEGER NOT NULL,
    excel_row INTEGER NOT NULL,
    destination TEXT NOT NULL DEFAULT 'CHITTAPUR',
    internal_vehicle_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_runs (
    run_id TEXT PRIMARY KEY,
    reporting_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    reference_sha256 TEXT NOT NULL,
    output_path TEXT NOT NULL,
    approved_vehicle_count INTEGER NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS vehicle_states (
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'PENDING',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    movement_point_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, registration),
    FOREIGN KEY (run_id) REFERENCES production_runs(run_id) ON DELETE CASCADE,
    FOREIGN KEY (registration) REFERENCES approved_vehicles(registration)
);

CREATE TABLE IF NOT EXISTS source_acquisitions (
    acquisition_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    extraction_version TEXT NOT NULL,
    point_count INTEGER NOT NULL,
    evidence_path TEXT,
    evidence_sha256 TEXT,
    acquired_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES production_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS gate_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_timestamp TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    distance_m REAL NOT NULL,
    uncertainty_seconds REAL NOT NULL DEFAULT 0.0,
    confidence TEXT NOT NULL,
    evidence_summary TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES production_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS open_trips (
    registration TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    gate_out_time TEXT NOT NULL,
    last_seen_time TEXT NOT NULL,
    max_distance_m REAL NOT NULL,
    source_evidence_ref TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (registration) REFERENCES approved_vehicles(registration)
);

CREATE TABLE IF NOT EXISTS completed_trips (
    trip_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    reporting_date TEXT NOT NULL,
    gate_out_time TEXT NOT NULL,
    gate_in_time TEXT NOT NULL,
    duration_seconds REAL NOT NULL,
    duration_hours REAL NOT NULL,
    total_km REAL NOT NULL,
    total_diesel_litres REAL NOT NULL,
    source_evidence_ref TEXT,
    excel_row INTEGER,
    excel_committed INTEGER NOT NULL DEFAULT 0,
    reconciliation_passed INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (registration) REFERENCES approved_vehicles(registration)
);

CREATE TABLE IF NOT EXISTS trip_revisions (
    revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    previous_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    FOREIGN KEY (trip_id) REFERENCES completed_trips(trip_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS validation_results (
    validation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    trip_id TEXT,
    check_name TEXT NOT NULL,
    passed INTEGER NOT NULL,
    details TEXT,
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS excel_publication_queue (
    trip_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    queued_at TEXT NOT NULL,
    published_at TEXT,
    FOREIGN KEY (trip_id) REFERENCES completed_trips(trip_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS report_publications (
    report_date TEXT NOT NULL,
    report_path TEXT NOT NULL,
    trip_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    excel_row INTEGER NOT NULL,
    published_at TEXT NOT NULL,
    readback_verified INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (report_date, report_path, trip_id),
    FOREIGN KEY (trip_id) REFERENCES completed_trips(trip_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS daily_vehicle_snapshots (
    registration TEXT NOT NULL,
    report_date TEXT NOT NULL,
    record_type TEXT NOT NULL,
    trip_id TEXT NOT NULL DEFAULT '',
    from_datetime TEXT,
    to_datetime TEXT,
    duration_hours REAL,
    total_km REAL,
    total_diesel_litres REAL,
    vehicle_status TEXT NOT NULL,
    loading_point TEXT,
    unloading_point TEXT,
    audit_reason TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (registration, report_date, record_type, trip_id)
);

CREATE TABLE IF NOT EXISTS checkpoints (
    run_id TEXT NOT NULL,
    registration TEXT NOT NULL,
    stage TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, registration, stage),
    FOREIGN KEY (run_id) REFERENCES production_runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS error_logs (
    error_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    registration TEXT,
    error_code TEXT NOT NULL,
    message TEXT NOT NULL,
    recovery_action TEXT,
    created_at TEXT NOT NULL
);
"""


class Database:
    """Thread-safe SQLite connection manager for DieselGuard."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _initialize(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)
            row = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = ?", (SCHEMA_VERSION,)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, datetime('now'))",
                    (SCHEMA_VERSION,),
                )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
