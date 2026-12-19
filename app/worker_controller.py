"""Isolated background worker controller for non-blocking Fleet Edge automation."""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from app.application_state import ApplicationState
from browser.authentication import AuthenticationManager
from browser.browser_recovery import BrowserRecovery, CircuitBreakerOpenError
from browser.locator_registry import LocatorRegistry
from browser.navigation import NavigationController
from browser.session_manager import BrowserProfileLockedError, SessionManager
from core.business_contract import (
    IST,
    CheckpointStage,
    ProcessingStatus,
    TripRecord,
    get_project_root,
    load_gate_config,
    load_settings,
    resolve_output_workbook_path,
)
from core.fuel_validator import validate_trip_metrics
from core.gate_detector import GateDetector
from core.reconciliation import reconcile_excel_readback, reconcile_trip_against_source
from core.reporting_window import resolve_frozen_reporting_date
from core.trip_calculator import calculate_trip_duration
from core.trip_pairing import pair_gate_events
from core.vehicle_master import VehicleMaster
from fleet_edge.date_time_selector import DateTimeSelector
from fleet_edge.playback_controller import PlaybackController
from fleet_edge.source_validator import validate_movement_source
from fleet_edge.vehicle_selector import VehicleSelector
from reporting.excel_readback import readback_vehicle_row
from reporting.excel_writer import ExcelLockedError, ExcelWriter
from reporting.report_reconciliation import reconcile_workbook_against_trips
from reporting.template_validator import validate_reference_workbook
from storage.checkpoint_manager import CheckpointManager
from storage.database import Database
from storage.evidence_store import EvidenceStore
from storage.repository import Repository

logger = logging.getLogger("dieselguard.worker")


class TrackingWorker(QObject):
    state_updated = Signal(object)
    log_message = Signal(str)
    finished = Signal(str)

    def __init__(
        self,
        override_date: Optional[date] = None,
        retry_failed_only: bool = False,
        vehicle_limit: Optional[int] = None,
        start_vehicles: Optional[list[str]] = None,
    ) -> None:
        super().__init__()
        self.override_date = override_date
        self.retry_failed_only = retry_failed_only
        self.vehicle_limit = vehicle_limit
        self.start_vehicles = start_vehicles
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stop_requested = False
        self.state = ApplicationState()

    def pause(self) -> None:
        self._pause_event.clear()
        self.state.is_paused = True
        self._emit_state()
        self._log("Execution paused by operator.")

    def resume(self) -> None:
        self._pause_event.set()
        self.state.is_paused = False
        self._emit_state()
        self._log("Execution resumed by operator.")

    def stop_safely(self) -> None:
        self._stop_requested = True
        self._pause_event.set()
        self._log("Safe stop requested. Finishing current atomic step...")

    def _emit_state(self) -> None:
        self.state_updated.emit(self.state)

    def _log(self, msg: str) -> None:
        ts = datetime.now(IST).strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        logger.info(msg)
        self.log_message.emit(line)

    def run(self) -> None:
        start_mono = time.monotonic()
        root = get_project_root()
        settings = load_settings()
        gate_cfg = load_gate_config()
        ref_path = root / settings["paths"]["reference_workbook"]
        reporting_date = resolve_frozen_reporting_date(self.override_date)
        out_path = resolve_output_workbook_path(settings, reporting_date=reporting_date)

        self.state.reporting_date = reporting_date
        self.state.output_file_path = str(out_path)
        self.state.is_running = True
        self.state.current_stage = "PREFLIGHT"
        self._emit_state()

        session: Optional[SessionManager] = None
        try:
            tmpl = validate_reference_workbook(ref_path)
            if not tmpl.valid:
                raise RuntimeError(f"Reference workbook validation failed: {tmpl.errors}")

            master = VehicleMaster.from_reference_workbook(ref_path)
            self.state.approved_vehicle_count = len(master)
            self._emit_state()
            self._log(
                f"Preflight OK: {len(master)} approved vehicles, reporting date {reporting_date.isoformat()}, "
                f"daily report: {out_path.name}."
            )

            db = Database(root / settings["paths"]["database_path"])
            repo = Repository(db)
            checkpoints = CheckpointManager(db)
            evidence = EvidenceStore(root / settings["paths"]["evidence_dir"])
            excel_writer = ExcelWriter(ref_path, out_path)
            excel_writer.ensure_output_initialized()

            # Crash/lock recovery: flush any pending Excel publications from prior runs immediately
            self._flush_pending_excel(repo, excel_writer, out_path, reporting_date, settings)

            run_id = repo.create_run(
                reporting_date=reporting_date,
                reference_sha256=tmpl.sha256,
                output_path=str(out_path),
                vehicles=master.vehicles,
            )
            self.state.run_id = run_id

            locators = LocatorRegistry()
            fe_cfg = settings["fleet_edge"]
            session = SessionManager(
                profile_dir=root / settings["paths"]["browser_profile_dir"],
                downloads_dir=root / settings["paths"]["downloads_dir"],
                headless=False,
                navigation_timeout_ms=fe_cfg["navigation_timeout_ms"],
                action_timeout_ms=fe_cfg["action_timeout_ms"],
            )
            self.state.connection_status = "CONNECTING"
            self._emit_state()
            page = session.start()
            self.state.connection_status = "CONNECTED"
            self._emit_state()

            auth = AuthenticationManager(locators, fe_cfg["login_url"], fe_cfg["base_url"])
            self.state.current_stage = "AUTHENTICATION"
            self._emit_state()
            ok_auth = auth.ensure_authenticated(
                page,
                wait_for_manual_login_seconds=300,
                on_status=self._log,
                stop_requested=lambda: self._stop_requested,
            )
            if not ok_auth:
                self.state.auth_status = "AUTHENTICATION_REQUIRED"
                self._emit_state()
                repo.finish_run(run_id, "BLOCKED_AUTH", "Authentication not completed.")
                self.finished.emit("BLOCKED: Authentication required.")
                return

            self.state.auth_status = "AUTHENTICATED"
            self._emit_state()

            nav = NavigationController(locators, fe_cfg["playback_url"], fe_cfg["reports_url"])
            v_sel = VehicleSelector(locators)
            dt_sel = DateTimeSelector(locators, nav)
            playback = PlaybackController(nav, v_sel, dt_sel)
            gate_detector = GateDetector(gate_cfg)
            recovery = BrowserRecovery(session, settings["execution"]["circuit_breaker_threshold"])

            if self.start_vehicles:
                wanted = {v.strip().upper() for v in self.start_vehicles}
                vehicles = [v for v in master.vehicles if v.registration in wanted]
            elif self.retry_failed_only:
                latest_run = repo.get_latest_run()
                if latest_run:
                    prev_states = repo.get_vehicle_states(latest_run["run_id"])
                    done_statuses = {
                        ProcessingStatus.COMPLETED.value,
                        ProcessingStatus.VERIFIED_NO_ACTIVITY.value,
                        ProcessingStatus.VERIFIED_NO_COMPLETED_TRIP.value,
                        ProcessingStatus.OPEN_TRIP.value,
                    }
                    retry_regs = {
                        st["registration"] for st in prev_states if st["status"] not in done_statuses
                    }
                    vehicles = [v for v in master.vehicles if v.registration in retry_regs]
                else:
                    vehicles = master.vehicles
            elif self.vehicle_limit:
                vehicles = master.vehicles[: self.vehicle_limit]
            else:
                vehicles = master.vehicles

            total = len(vehicles)

            for idx, vehicle in enumerate(vehicles, start=1):
                self._pause_event.wait()
                if self._stop_requested:
                    self._log("Stopped safely by operator.")
                    break

                reg = vehicle.registration
                self.state.current_vehicle = reg
                self.state.vehicles_attempted = idx
                self.state.current_stage = "VEHICLE_SELECTION"
                self.state.elapsed_seconds = time.monotonic() - start_mono
                self.state.progress_percent = round(((idx - 1) / max(1, total)) * 100.0, 1)
                if idx > 1:
                    avg_per_v = self.state.elapsed_seconds / (idx - 1)
                    self.state.eta_seconds = round(avg_per_v * (total - idx + 1), 1)
                self._emit_state()

                if not auth.is_authenticated(page):
                    self.state.auth_status = "AUTHENTICATION_REQUIRED"
                    self._emit_state()
                    self._log("Session expired. Waiting for authorized re-authentication...")
                    if not auth.ensure_authenticated(
                        page, on_status=self._log, stop_requested=lambda: self._stop_requested
                    ):
                        break
                    self.state.auth_status = "AUTHENTICATED"

                self._process_single_vehicle(
                    run_id=run_id,
                    vehicle_reg=reg,
                    excel_row=vehicle.excel_row,
                    reporting_date=reporting_date,
                    page=page,
                    playback=playback,
                    gate_detector=gate_detector,
                    repo=repo,
                    checkpoints=checkpoints,
                    evidence=evidence,
                    excel_writer=excel_writer,
                    settings=settings,
                    recovery=recovery,
                )

                self._flush_pending_excel(repo, excel_writer, out_path, reporting_date, settings)

            committed = [t for t in repo.get_completed_trips(run_id) if t.excel_committed]
            manifest_path = root / settings["paths"]["logs_dir"] / f"reconciliation_{run_id}.json"
            recon = reconcile_workbook_against_trips(out_path, committed, manifest_path)
            self._log(
                f"Final reconciliation: passed={recon.passed}, verified_rows={recon.verified_rows}, failed_rows={recon.failed_rows}"
            )
            repo.finish_run(run_id, "COMPLETED" if recon.passed else "PARTIAL")
            self.state.progress_percent = 100.0
            self.state.current_stage = "COMPLETED"
            self.state.elapsed_seconds = time.monotonic() - start_mono
            self.state.is_running = False
            self._emit_state()
            self.finished.emit("COMPLETED")

        except BrowserProfileLockedError as exc:
            self._log(f"ERROR: {exc}")
            self.state.connection_status = "PROFILE_LOCKED"
            self.state.is_running = False
            self._emit_state()
            self.finished.emit(f"ERROR: {exc}")
        except CircuitBreakerOpenError as exc:
            self._log(f"CIRCUIT BREAKER: {exc}")
            self.state.is_running = False
            self._emit_state()
            self.finished.emit(f"STOPPED: {exc}")
        except Exception as exc:
            logger.exception("Fatal worker error")
            self._log(f"FATAL ERROR: {exc}")
            self.state.is_running = False
            self._emit_state()
            self.finished.emit(f"ERROR: {exc}")
        finally:
            if session is not None:
                session.stop()

    def _process_single_vehicle(
        self,
        run_id: str,
        vehicle_reg: str,
        excel_row: int,
        reporting_date: date,
        page: Any,
        playback: PlaybackController,
        gate_detector: GateDetector,
        repo: Repository,
        checkpoints: CheckpointManager,
        evidence: EvidenceStore,
        excel_writer: ExcelWriter,
        settings: dict[str, Any],
        recovery: BrowserRecovery,
    ) -> None:
        ok, status, all_points, vin, msg = playback.acquire_movement_history_7d(page, vehicle_reg)
        if not ok:
            repo.update_vehicle_state(
                run_id, vehicle_reg, status, "PLAYBACK_LOAD", last_error=msg, increment_attempts=True
            )
            self.state.failed_vehicles += 1
            self._log(f"{vehicle_reg}: {status.value} — {msg}")
            return

        checkpoints.save_checkpoint(run_id, vehicle_reg, CheckpointStage.VEHICLE_IDENTITY_VERIFIED, {"vin": vin})

        src_val = validate_movement_source(all_points, vehicle_reg)
        if not src_val.valid:
            repo.update_vehicle_state(
                run_id, vehicle_reg, src_val.status, "SOURCE_VALIDATION", last_error="; ".join(src_val.errors)
            )
            if src_val.status == ProcessingStatus.VERIFIED_NO_ACTIVITY:
                self.state.verified_no_trip += 1
                self.state.vehicles_reconciled += 1
            else:
                self.state.failed_vehicles += 1
            self._log(f"{vehicle_reg}: {src_val.status.value} (0 points)")
            return

        checkpoints.save_checkpoint(
            run_id, vehicle_reg, CheckpointStage.SOURCE_ACQUISITION_COMPLETED, {"points": len(all_points)}
        )
        gate_res = gate_detector.detect(all_points)
        repo.save_gate_events(run_id, gate_res.gate_events)
        checkpoints.save_checkpoint(run_id, vehicle_reg, CheckpointStage.GATE_EVENTS_DETECTED)

        # Pair all completed cycles in the 7-day window (latest completed cycle attributed to its Gate IN date)
        pairing = pair_gate_events(gate_res.gate_events, reporting_date_filter=None)

        # Adaptive lookback: if no completed cycle found in 7d window, expand to days 8-14
        if not pairing.completed_cycles:
            from datetime import timedelta
            now_ist = datetime.now(IST)
            seg_end = now_ist - timedelta(days=7)
            seg_start = now_ist - timedelta(days=14)
            ok_seg, older_pts = playback.acquire_movement_history_segment(
                page, vehicle_reg, vin, seg_start, seg_end
            )
            if ok_seg and older_pts:
                merged = playback._deduplicate_points(older_pts + all_points)
                if len(merged) > len(all_points):
                    all_points = merged
                    gate_res = gate_detector.detect(all_points)
                    repo.save_gate_events(run_id, gate_res.gate_events)
                    pairing = pair_gate_events(gate_res.gate_events, reporting_date_filter=None)
                    self._log(f"{vehicle_reg}: Adaptive 14d lookback merged {len(all_points)} total pts.")

        if gate_res.open_trip is not None:
            repo.upsert_open_trip(run_id, gate_res.open_trip)
            self.state.open_trips += 1

        if not pairing.completed_cycles:
            status = ProcessingStatus.OPEN_TRIP if gate_res.open_trip else ProcessingStatus.VERIFIED_NO_COMPLETED_TRIP
            repo.update_vehicle_state(
                run_id, vehicle_reg, status, "GATE_DETECTION", movement_point_count=len(all_points)
            )
            if status == ProcessingStatus.VERIFIED_NO_COMPLETED_TRIP:
                self.state.verified_no_trip += 1
            self.state.vehicles_reconciled += 1
            self._log(f"{vehicle_reg}: {status.value} ({len(all_points)} pts)")
            return

        cycle = pairing.completed_cycles[-1]
        ok_m, status_m, metrics, msg_m = playback.extract_exact_interval_metrics(
            page, vehicle_reg, vin, cycle.gate_out_time, cycle.gate_in_time
        )
        if not ok_m or metrics is None:
            repo.update_vehicle_state(run_id, vehicle_reg, status_m, "EXACT_TRIP_APPLY", last_error=msg_m)
            self.state.failed_vehicles += 1
            self._log(f"{vehicle_reg}: {status_m.value} — {msg_m}")
            return

        ev_path, _ = evidence.save_json_evidence(run_id, vehicle_reg, "trip_summary", metrics.model_dump())
        metrics.raw_evidence_ref = str(ev_path)

        fuel_val = validate_trip_metrics(metrics)
        if not fuel_val.valid:
            repo.update_vehicle_state(run_id, vehicle_reg, fuel_val.status, "FUEL_VALIDATION", last_error=fuel_val.reason)
            self.state.failed_vehicles += 1
            self._log(f"{vehicle_reg}: {fuel_val.status.value} — {fuel_val.reason}")
            return

        dur = calculate_trip_duration(cycle.gate_out_time, cycle.gate_in_time)
        trip_id = TripRecord.build_trip_id(vehicle_reg, cycle.gate_out_time, cycle.gate_in_time)
        trip = TripRecord(
            trip_id=trip_id,
            vehicle_registration=vehicle_reg,
            reporting_date=cycle.reporting_date,
            gate_out_time=cycle.gate_out_time,
            gate_in_time=cycle.gate_in_time,
            duration_seconds=dur.duration_seconds,
            duration_hours=dur.duration_hours,
            total_km=fuel_val.total_km or 0.0,
            total_diesel_litres=fuel_val.total_diesel_litres or 0.0,
            source_evidence_ref=str(ev_path),
            excel_row=excel_row,
        )

        recon = reconcile_trip_against_source(trip, metrics)
        if not recon.passed:
            repo.update_vehicle_state(
                run_id, vehicle_reg, ProcessingStatus.RECONCILIATION_FAILED, "RECONCILIATION",
                last_error="; ".join(recon.discrepancies),
            )
            self.state.failed_vehicles += 1
            return

        trip.reconciliation_passed = True
        repo.save_completed_trip_and_queue_excel(
            run_id,
            trip,
            report_date=reporting_date,
            report_path=str(excel_writer.output_path),
        )
        repo.clear_open_trip(vehicle_reg)
        checkpoints.save_checkpoint(run_id, vehicle_reg, CheckpointStage.DATABASE_COMMITTED)

        self.state.verified_completed_trips += 1
        self.state.vehicles_reconciled += 1
        repo.update_vehicle_state(
            run_id, vehicle_reg, ProcessingStatus.COMPLETED, "COMPLETED", movement_point_count=len(all_points)
        )
        self._log(
            f"{vehicle_reg}: VERIFIED TRIP {cycle.gate_out_time.strftime('%d-%m %H:%M')} -> "
            f"{cycle.gate_in_time.strftime('%d-%m %H:%M')} ({dur.formatted_hh_mm}) | "
            f"{trip.total_km} km | {trip.total_diesel_litres} L"
        )

    def _flush_pending_excel(
        self,
        repo: Repository,
        excel_writer: ExcelWriter,
        out_path: Path,
        reporting_date: date,
        settings: dict[str, Any],
    ) -> None:
        pending = repo.get_pending_excel_publications()
        self.state.pending_excel_publications = len(pending)
        for trip in pending:
            try:
                row = excel_writer.publish_trip(
                    trip,
                    max_lock_retries=settings["execution"]["max_excel_lock_retries"],
                    retry_delay_seconds=settings["execution"]["excel_lock_retry_delay_seconds"],
                )
                rb = readback_vehicle_row(out_path, row)
                check = reconcile_excel_readback(
                    trip, rb.registration, rb.from_datetime, rb.to_datetime, rb.total_km, rb.total_diesel
                )
                if not check.passed:
                    repo.mark_excel_pending_error(trip.trip_id, "; ".join(check.discrepancies))
                    continue
                repo.mark_excel_committed(trip.trip_id, row)
                repo.record_report_publication(
                    reporting_date, str(out_path), trip.trip_id, trip.vehicle_registration, row
                )
                self.state.excel_committed_trips += 1
                self.state.last_excel_update = datetime.now(IST)
                self._log(f"Excel committed & readback verified: {trip.vehicle_registration} (row {row})")
            except ExcelLockedError as exc:
                repo.mark_excel_pending_error(trip.trip_id, str(exc))
                self._log(f"EXCEL SAVE PENDING (file locked): {trip.vehicle_registration}")
                break
        self.state.pending_excel_publications = len(repo.get_pending_excel_publications())
        self._emit_state()
