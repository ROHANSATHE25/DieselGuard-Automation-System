# DieselGuard — Autonomous Fleet Diesel & Trip Tracking Automation System

DieselGuard is a standalone Python desktop and CLI automation platform for end-to-end fleet diesel tracking, direction-aware gate-to-gate trip detection, historical operational lifecycle reconstruction, and progressive Excel reporting.

---

## Architecture

```text
DieselGuard/
├── main.py                  # Unified CLI & PySide6 GUI entrypoint
├── pyproject.toml           # Project metadata & pytest configuration
├── requirements.txt         # Pinned runtime & dev dependencies
├── AGENTS.md                # Permanent engineering & data-integrity contract
├── config/
│   ├── settings.json        # Paths, timeouts, and execution thresholds
│   ├── gate_config.json     # Protected directional loading gate configuration
│   └── locator_config.json  # UI selector registry
├── app/
│   ├── control_panel.py     # Dark-navy PySide6 industrial desktop Control Panel
│   ├── worker_controller.py # Non-blocking background daily tracking worker
│   ├── historical_worker.py # Multi-segment date-wise historical reconstruction worker
│   └── application_state.py # Real-time UI state snapshot model
├── browser/
│   ├── session_manager.py   # Dedicated persistent Playwright Chromium session
│   ├── authentication.py    # Authorized interactive session check & re-auth
│   ├── navigation.py        # Playback & page-readiness navigation controller
│   ├── locator_registry.py  # Centralized selector lookup
│   └── browser_recovery.py  # Bounded retry & circuit-breaker recovery
├── core/
│   ├── business_contract.py # Pydantic models, IST timezone, and path resolution
│   ├── gate_detector.py     # Direction-aware Gate OUT / Gate IN state machine
│   ├── trip_pairing.py      # Chronological Gate OUT -> Gate IN cycle pairing
│   ├── trip_calculator.py   # Full-precision gate-to-gate elapsed duration
│   ├── fuel_validator.py    # Actual KM & diesel validation (no fabricated zeros)
│   ├── trip_lifecycle.py    # 6-status operational lifecycle, dwell unloading, overlap resolution
│   ├── reconciliation.py    # Source-to-DB-to-Excel readback reconciliation
│   ├── reporting_window.py  # Dynamic Asia/Kolkata date resolution & rollover
│   └── vehicle_master.py    # Approved fleet roster loader
├── fleet_edge/
│   ├── vehicle_selector.py  # Exact registration dropdown verification
│   ├── date_time_selector.py# Calendar & custom date-time APPLY controller
│   ├── playback_controller.py # Chunked telemetry quiet-settle & metric extraction
│   └── source_validator.py  # Cross-vehicle contamination & schema validation
├── reporting/
│   ├── excel_writer.py      # Atomic progressive daily Excel publisher
│   ├── historical_excel_writer.py # Locked 9-column, multi-sheet date-wise Excel writer
│   ├── excel_readback.py    # Physical workbook reopen & cell-level readback
│   ├── report_reconciliation.py # Full-workbook reconciliation manifest generator
│   └── template_validator.py# Reference workbook integrity validator
├── storage/
│   ├── database.py          # Thread-safe SQLite WAL schema & transaction manager
│   ├── repository.py        # Runs, trips, report-level publication & snapshot persistence
│   ├── checkpoint_manager.py# Crash-safe stage checkpoints
│   └── evidence_store.py    # Immutable JSON source evidence storage
├── scripts/                 # Windows setup, launch, build, and shortcut helpers
└── tests/                   # Unit, integration, and regression test suites
```

---

## Tech Stack

- **Language:** Python 3.12+
- **Browser Automation:** Playwright (dedicated persistent Chromium profile)
- **Desktop GUI:** PySide6 (Qt for Python)
- **Data Validation & Modeling:** Pydantic v2
- **Database:** SQLite (WAL mode with foreign keys and atomic transactions)
- **Excel Generation & Readback:** OpenPyXL (atomic temp-file replacement + physical readback)
- **Testing:** Pytest

---

## Installation & Setup

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies and Playwright Chromium
pip install -r requirements.txt
playwright install chromium
```

### Configuration

1. Place your approved vehicle master template workbook at `reference/TRACKING DIESEL.xlsx` (excluded from Git).
2. Review `config/settings.json` and `config/gate_config.json` for your environment paths and gate coordinates.
3. No plaintext passwords or API keys are stored in code or config; authentication is performed interactively in the dedicated persistent Chromium profile (`runtime/browser_profile/`).

---

## Execution

```powershell
# Preflight validation
python main.py --preflight

# Launch Desktop Control Panel (GUI)
python main.py

# Run live daily tracking (CLI)
python main.py --run-live

# Run live date-wise historical tracking (CLI)
python main.py --run-historical --from-date 2026-12-01 --to-date 2026-12-18

# Run unit, integration, and regression tests
pytest
```

---

## Security & Privacy

- All runtime data (`runtime/`), SQLite databases (`*.db`), browser sessions, logs, and actual Excel workbooks (`*.xlsx`, `reference/`) are excluded via `.gitignore`.
- Never commit credentials, session cookies, or proprietary fleet records to version control.
