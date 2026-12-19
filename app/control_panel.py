"""Professional dark-navy industrial desktop Control Panel for DieselGuard (Section 7)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.application_state import ApplicationState
from app.worker_controller import TrackingWorker
from core.business_contract import load_settings, resolve_output_workbook_path

DARK_NAVY_QSS = """
QMainWindow, QWidget {
    background-color: #0B192C;
    color: #E2E8F0;
    font-family: 'Segoe UI', sans-serif;
}
QFrame#Card {
    background-color: #132642;
    border: 1px solid #1E3A5F;
    border-radius: 8px;
    padding: 8px;
}
QLabel#Title {
    font-size: 20px;
    font-weight: 700;
    color: #FFFFFF;
}
QLabel#CardLabel {
    font-size: 11px;
    color: #94A3B8;
    font-weight: 600;
}
QLabel#CardValue {
    font-size: 17px;
    font-weight: 700;
    color: #38BDF8;
}
QPushButton {
    background-color: #1E3A5F;
    color: #FFFFFF;
    border: 1px solid #2D5282;
    border-radius: 6px;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2B4C7E;
}
QPushButton#PrimaryBtn {
    background-color: #0284C7;
    border: 1px solid #38BDF8;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0369A1;
}
QPushButton#DangerBtn {
    background-color: #991B1B;
    border: 1px solid #EF4444;
}
QProgressBar {
    border: 1px solid #1E3A5F;
    border-radius: 6px;
    background-color: #132642;
    text-align: center;
    color: #FFFFFF;
    font-weight: 600;
    height: 22px;
}
QProgressBar::chunk {
    background-color: #0284C7;
    border-radius: 5px;
}
QPlainTextEdit {
    background-color: #07111F;
    color: #CBD5E1;
    border: 1px solid #1E3A5F;
    border-radius: 6px;
    font-family: 'Consolas', monospace;
    font-size: 12px;
}
"""


class ControlPanelWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("DieselGuard — Fleet Diesel Tracking")
        self.resize(1120, 760)
        self.setStyleSheet(DARK_NAVY_QSS)

        self._thread: Optional[QThread] = None
        self._worker: Optional[TrackingWorker] = None
        self._settings = load_settings()
        self._output_path = resolve_output_workbook_path(self._settings)
        self._last_state = ApplicationState(output_file_path=str(self._output_path))

        self._build_ui()

    def _make_card(self, title: str, initial: str = "-") -> tuple[QFrame, QLabel]:
        frame = QFrame()
        frame.setObjectName("Card")
        layout = QVBoxLayout(frame)
        lbl = QLabel(title.upper())
        lbl.setObjectName("CardLabel")
        val = QLabel(initial)
        val.setObjectName("CardValue")
        layout.addWidget(lbl)
        layout.addWidget(val)
        return frame, val

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(16, 14, 16, 14)
        root_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_lbl = QLabel("DieselGuard — Fleet Diesel Tracking")
        title_lbl.setObjectName("Title")
        header.addWidget(title_lbl)
        header.addStretch()
        path_box = QVBoxLayout()
        self.lbl_filename = QLabel(f"Daily Report: {self._output_path.name}")
        self.lbl_filename.setStyleSheet("color: #38BDF8; font-size: 13px; font-weight: 700;")
        self.lbl_output_path = QLabel(f"Output Path: {self._output_path}")
        self.lbl_output_path.setStyleSheet("color: #94A3B8; font-size: 11px;")
        path_box.addWidget(self.lbl_filename)
        path_box.addWidget(self.lbl_output_path)
        header.addLayout(path_box)
        root_layout.addLayout(header)

        # Status Grid
        grid = QGridLayout()
        grid.setSpacing(10)
        cards = [
            ("Reporting Date (IST)", "AUTO", "val_date"),
            ("Total Approved Trucks", "58", "val_total"),
            ("Trucks Attempted", "0", "val_attempted"),
            ("Trucks Reconciled", "0", "val_reconciled"),
            ("Verified Completed Trips", "0", "val_completed"),
            ("Excel-Committed Trips", "0", "val_excel_committed"),
            ("Pending Excel Pubs", "0", "val_pending_xl"),
            ("Open Trips", "0", "val_open"),
            ("Verified No-Trip", "0", "val_notrip"),
            ("Failed / Unresolved", "0", "val_failed"),
            ("Current Truck", "-", "val_curr_veh"),
            ("Execution Stage", "IDLE", "val_stage"),
            ("Fleet Edge Connection", "DISCONNECTED", "val_conn"),
            ("Browser Auth Status", "NOT_AUTHENTICATED", "val_auth"),
            ("Last Excel Save", "-", "val_last_xl"),
        ]
        for idx, (label, init, attr) in enumerate(cards):
            frame, val_lbl = self._make_card(label, init)
            setattr(self, attr, val_lbl)
            grid.addWidget(frame, idx // 5, idx % 5)
        root_layout.addLayout(grid)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        root_layout.addWidget(self.progress_bar)

        # Controls Row 1
        btn_row1 = QHBoxLayout()
        self.btn_start = QPushButton("Start Tracking")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.clicked.connect(self._on_start)

        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self._on_pause)

        self.btn_resume = QPushButton("Resume")
        self.btn_resume.clicked.connect(self._on_resume)

        self.btn_stop = QPushButton("Stop Safely")
        self.btn_stop.setObjectName("DangerBtn")
        self.btn_stop.clicked.connect(self._on_stop)

        self.btn_retry = QPushButton("Retry Failed Trucks")
        self.btn_retry.clicked.connect(self._on_retry_failed)

        for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_stop, self.btn_retry):
            btn_row1.addWidget(b)
        root_layout.addLayout(btn_row1)

        # Controls Row 2
        btn_row2 = QHBoxLayout()
        self.btn_open_excel = QPushButton("Open Today's Excel")
        self.btn_open_excel.clicked.connect(self._on_open_excel)

        self.btn_open_folder = QPushButton("Open Reports Folder")
        self.btn_open_folder.clicked.connect(self._on_open_folder)

        self.btn_reconnect = QPushButton("Reconnect Fleet Edge")
        self.btn_reconnect.clicked.connect(self._on_start)

        self.btn_summary = QPushButton("View Run Summary")
        self.btn_summary.clicked.connect(self._on_view_summary)

        for b in (self.btn_open_excel, self.btn_open_folder, self.btn_reconnect, self.btn_summary):
            btn_row2.addWidget(b)
        root_layout.addLayout(btn_row2)

        # Live Operational Log
        log_lbl = QLabel("LIVE OPERATIONAL LOG")
        log_lbl.setObjectName("CardLabel")
        root_layout.addWidget(log_lbl)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        root_layout.addWidget(self.log_box, stretch=1)

    def _start_worker(self, retry_failed_only: bool = False) -> None:
        if self._thread is not None and self._thread.isRunning():
            QMessageBox.information(self, "DieselGuard", "Tracking is already running.")
            return
        self._thread = QThread()
        self._worker = TrackingWorker(retry_failed_only=retry_failed_only)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.state_updated.connect(self._on_state_updated)
        self._worker.log_message.connect(self._append_log)
        self._worker.finished.connect(self._on_finished)
        self._worker.finished.connect(self._thread.quit)
        self._thread.start()

    def _on_start(self) -> None:
        self._start_worker(retry_failed_only=False)

    def _on_retry_failed(self) -> None:
        self._start_worker(retry_failed_only=True)

    def _on_pause(self) -> None:
        if self._worker:
            self._worker.pause()

    def _on_resume(self) -> None:
        if self._worker:
            self._worker.resume()

    def _on_stop(self) -> None:
        if self._worker:
            self._worker.stop_safely()

    def _on_open_excel(self) -> None:
        p = Path(self._last_state.output_file_path or self._output_path)
        if p.exists():
            os.startfile(str(p))
        else:
            QMessageBox.warning(self, "DieselGuard", f"Excel report not yet generated at:\n{p}")

    def _on_open_folder(self) -> None:
        p = Path(self._last_state.output_file_path or self._output_path).parent
        p.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(p)])

    def _on_view_summary(self) -> None:
        s = self._last_state
        msg = (
            f"Run ID: {s.run_id or 'N/A'}\n"
            f"Reporting Date: {s.reporting_date or 'N/A'}\n"
            f"Approved Vehicles: {s.approved_vehicle_count}\n"
            f"Attempted: {s.vehicles_attempted}\n"
            f"Reconciled: {s.vehicles_reconciled}\n"
            f"Verified Completed Trips: {s.verified_completed_trips}\n"
            f"Open Trips: {s.open_trips}\n"
            f"Verified No-Trip: {s.verified_no_trip}\n"
            f"Failed / Unresolved: {s.failed_vehicles}\n"
            f"Excel Committed: {s.excel_committed_trips}\n"
            f"Pending Excel: {s.pending_excel_publications}\n"
            f"Output: {s.output_file_path}"
        )
        QMessageBox.information(self, "DieselGuard — Run Summary", msg)

    def _on_state_updated(self, state: ApplicationState) -> None:
        self._last_state = state
        self.val_conn.setText(state.connection_status)
        self.val_auth.setText(state.auth_status)
        self.val_date.setText(state.reporting_date.isoformat() if state.reporting_date else "AUTO")
        self.val_total.setText(str(state.approved_vehicle_count))
        self.val_attempted.setText(str(state.vehicles_attempted))
        self.val_curr_veh.setText(state.current_vehicle)
        self.val_stage.setText(state.current_stage)
        self.val_reconciled.setText(str(state.vehicles_reconciled))
        self.val_completed.setText(str(state.verified_completed_trips))
        self.val_excel_committed.setText(str(state.excel_committed_trips))
        self.val_open.setText(str(state.open_trips))
        self.val_notrip.setText(str(state.verified_no_trip))
        self.val_failed.setText(str(state.failed_vehicles))
        self.val_pending_xl.setText(str(state.pending_excel_publications))

        if state.output_file_path:
            out_p = Path(state.output_file_path)
            self.lbl_filename.setText(f"Daily Report: {out_p.name}")
            self.lbl_output_path.setText(f"Output Path: {out_p}")
        if state.last_excel_update:
            self.val_last_xl.setText(state.last_excel_update.strftime("%H:%M:%S"))
        self.progress_bar.setValue(int(state.progress_percent))

    def _append_log(self, line: str) -> None:
        self.log_box.appendPlainText(line)

    def _on_finished(self, status: str) -> None:
        self._append_log(f"--- Run finished: {status} ---")
