"""DieselGuard — Main Entrypoint (GUI, Preflight, & Live CLI)."""

from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from core.business_contract import (
    get_project_root,
    load_gate_config,
    load_settings,
    resolve_output_workbook_path,
)
from core.vehicle_master import VehicleMaster
from reporting.template_validator import validate_reference_workbook
from storage.database import Database


def setup_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "dieselguard.log"
    handler = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[handler, logging.StreamHandler(sys.stdout)],
    )


def run_preflight() -> int:
    root = get_project_root()
    settings = load_settings()
    gate_cfg = load_gate_config()
    ref_path = root / settings["paths"]["reference_workbook"]
    out_path = resolve_output_workbook_path(settings)

    tmpl = validate_reference_workbook(ref_path)
    if not tmpl.valid:
        print(f"PREFLIGHT FAILED: {tmpl.errors}")
        return 1

    master = VehicleMaster.from_reference_workbook(ref_path)
    db = Database(root / settings["paths"]["database_path"])
    print("DieselGuard PREFLIGHT: PASSED")
    print(f"  Project Root: {root}")
    print(f"  Reference SHA-256: {tmpl.sha256}")
    print(f"  Approved Vehicles: {len(master)}")
    print(f"  Gate OUT: {gate_cfg.gate_out.latitude}, {gate_cfg.gate_out.longitude}")
    print(f"  Gate IN:  {gate_cfg.gate_in.latitude}, {gate_cfg.gate_in.longitude}")
    print(f"  Database: {db.db_path}")
    print(f"  Output Path: {out_path}")
    return 0


def run_live_cli(limit: int | None = None, vehicles: list[str] | None = None) -> int:
    from app.worker_controller import TrackingWorker

    worker = TrackingWorker(vehicle_limit=limit, start_vehicles=vehicles)
    worker.run()
    s = worker.state
    print("=== DieselGuard LIVE RUN SUMMARY ===")
    print(f"Run ID: {s.run_id}")
    print(f"Reporting Date: {s.reporting_date}")
    print(f"Approved Vehicles: {s.approved_vehicle_count}")
    print(f"Attempted: {s.vehicles_attempted}")
    print(f"Reconciled: {s.vehicles_reconciled}")
    print(f"Verified Completed Trips: {s.verified_completed_trips}")
    print(f"Open Trips: {s.open_trips}")
    print(f"Verified No-Trip: {s.verified_no_trip}")
    print(f"Failed / Unresolved: {s.failed_vehicles}")
    print(f"Excel Committed: {s.excel_committed_trips}")
    print(f"Pending Excel: {s.pending_excel_publications}")
    print(f"Elapsed Seconds: {s.elapsed_seconds:.1f}")
    print(f"Output File: {s.output_file_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="DieselGuard — Fleet Diesel Tracking")
    parser.add_argument("--preflight", action="store_true", help="Run Stage 0 preflight checks and exit.")
    parser.add_argument("--run-live", action="store_true", help="Run live Fleet Edge production pipeline.")
    parser.add_argument("--run-historical", action="store_true", help="Run historical date-wise workbook generation.")
    parser.add_argument("--no-live", action="store_true", help="Reconstruct historical workbook from verified DB without opening browser.")
    parser.add_argument("--from-date", type=str, default="2026-12-01", help="Historical start date (YYYY-MM-DD).")
    parser.add_argument("--to-date", type=str, default="2026-12-18", help="Historical end date (YYYY-MM-DD).")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of vehicles for staged runs.")
    parser.add_argument("--vehicles", nargs="*", default=None, help="Specific approved vehicle registrations.")
    args = parser.parse_args()

    root = get_project_root()
    settings = load_settings()
    setup_logging(root / settings["paths"]["logs_dir"])

    if args.preflight:
        return run_preflight()

    if args.run_historical:
        from datetime import date
        from app.historical_worker import run_historical_reconciliation
        summary = run_historical_reconciliation(
            from_date=date.fromisoformat(args.from_date),
            to_date=date.fromisoformat(args.to_date),
            vehicles_filter=args.vehicles,
            live=not args.no_live,
        )
        print("=== DieselGuard HISTORICAL RUN SUMMARY ===")
        for k, v in summary.items():
            print(f"  {k}: {v}")
        return 0

    if args.run_live:
        return run_live_cli(limit=args.limit, vehicles=args.vehicles)

    from PySide6.QtWidgets import QApplication
    from app.control_panel import ControlPanelWindow

    app = QApplication(sys.argv)
    app.setApplicationName("DieselGuard")
    win = ControlPanelWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
