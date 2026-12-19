# AGENTS.md — DieselGuard Permanent Engineering Contract

Every coding agent and maintainer modifying `DieselGuard` MUST read and enforce these permanent rules.

## 1. Absolute Project Isolation
- `DieselGuard` is completely independent of `DieselTrack_Pro`.
- NEVER modify, delete, or share runtime state, databases, browser profiles, checkpoints, logs, or output directories with `DieselTrack_Pro`.
- NEVER reuse `DieselTrack_Pro`'s Brave extension or Native Messaging Bridge.

## 2. Protected Business Definitions & Gate Coordinates
- Timezone is `Asia/Kolkata`.
- Protected Gate OUT: `17.12043914472357, 77.12578792282171`
- Protected Gate IN: `17.12036939427473, 77.12637766577495`
- Do NOT relocate gates or change protected business definitions without explicit owner authorization.
- Proximity alone is NEVER proof of a gate crossing. Direction-aware state machine transitions with departure confirmation (300m) and delivery distance (5000m) are mandatory.

## 3. Authorized Fleet Edge Interaction
- Use Playwright with a dedicated persistent Chromium profile (`runtime/browser_profile/`).
- No external API keys or undocumented endpoints.
- NEVER bypass authentication, CAPTCHA, MFA, or website security controls.
- NEVER store plaintext passwords or use stealth/fingerprint-spoofing plugins.

## 4. Exact Vehicle Verification
- Dynamically load the approved vehicle master from `reference/TRACKING DIESEL.xlsx`.
- Normalize only harmless whitespace and case; never silently alter registration characters.
- Verify exact registration identity before and after vehicle selection and before accepting any extracted data.

## 5. Automatic Date Selection & Lookback
- Resolve reporting date dynamically in `Asia/Kolkata` at run start and freeze it for the entire run.
- Use adaptive bounded lookback (up to `max_lookback_days`) to capture trips that started on earlier dates and returned on the reporting date.
- Classify `INCOMPLETE_SOURCE` rather than fabricating Gate OUT timestamps.

## 6. Actual KM & Diesel Requirements (No Fabricated Values)
- Extract actual gate-to-gate KM and actual diesel consumed in litres from Fleet Edge after exact interval selection and APPLY verification.
- NEVER use estimated mileage, tank-level deltas, straight-line GPS distance, historical averages, or fabricated fallback values.
- If fuel evidence is missing, classify `INCOMPLETE_FUEL_EVIDENCE` and never write `0` for unavailable data.

## 7. Permanent Daily Report Generation & Progressive Excel Publication
- Reference workbook `reference/TRACKING DIESEL.xlsx` is immutable.
- Generate **one authoritative Excel workbook per reporting date** in `Desktop\DieselGuard Reports\`.
- Resolve the reporting date dynamically in `Asia/Kolkata` at run start and freeze it for the entire run, even across midnight.
- Exact dated filename convention: `TRACKING DIESEL_DDMMMYYYY.xlsx` (e.g., `TRACKING DIESEL_18Dec2026.xlsx`). Never append `(1)`, `FINAL`, `NEW`, `UPDATED`, or `COPY`.
- **Historical daily report preservation**: never overwrite or modify previous dates' reports.
- **Same-day resume & report-level publication idempotency**: separate database-level deduplication (`completed_trips`) from report-level publication tracking (`report_publications` keyed by `(report_date, report_path, trip_id)`). Never assume a DB-committed trip is present in today's workbook without verifying `report_publications` and physical Excel readback.
- **Truck-level vs. trip-level metrics**: always enforce `Approved trucks = Reconciled trucks + Unresolved trucks` separately from trip-level counts (`Verified completed trips`, `Open trips`, `Excel-committed`, `Pending Excel`).
- Preserve all worksheets, headers, formulas, formatting, column widths, row heights, merged cells, and approved business column mappings (F=FROM, G=TO, H=TIME, I=TOTAL TRIP KM, J=TOTAL DISEL).
- **Immediate per-trip Excel publication**: publish progressively immediately after every independently verified completed trip using atomic temp-file replacement and **mandatory physical Excel readback** before marking `EXCEL_COMMITTED`.
- **Excel lock recovery**: if the daily workbook is open/locked by Windows, preserve the verified record in SQLite as `EXCEL_SAVE_PENDING`, retry with bounded recovery, and never force-close Excel or falsely claim publication.

## 8. Database, Checkpoints & Reconciliation
- Use dedicated SQLite (`runtime/database/dieselguard.db`) in WAL mode with foreign keys and unique trip identities.
- Persist checkpoints after every verified stage and support crash-safe resume.
- Reconcile Fleet Edge source ↔ raw evidence ↔ gate events ↔ trip record ↔ SQLite ↔ physical Excel ↔ Control Panel.

## 9. Testing & Production Acceptance
- All unit, integration, and regression scenarios must pass before release.
- Separate synthetic test fixtures from live production data; never publish synthetic data to the production Excel report.
- Never declare production success without verified live business data and physical Excel readback.

## 10. DieselGuard 2.0 — Fleet Edge Only & Locked 9-Column Production Contract
- **Fleet Edge ONLY — Zero LR Dependency:** No LR file, LR parser, LR lookup, LR column, or LR runtime dependency may exist in the active execution path.
- **Locked 9-Column Main Excel Format (`A–I`):** `A: TRUCK NO`, `B: FROM (DATE TIME)`, `C: TO (DATE TIME)`, `D: TIME (HRS)` (numeric decimal hours, grouped under `TRIP TIME` `B1:D1`), `E: TOTAL TRIP KM`, `F: TOTAL DISEL`, `G: VEHICLE STATUS`, `H: LOADING POINT`, `I: UNLOADING POINT`. No extra columns or diagnostic sheets inside the main production workbook; keep all technical diagnostics in `DIESELGUARD_AUDIT.xlsx`.
- **Strict Blank Policy for Active Trips:** Carry original verified `FROM (DATE TIME)` across active daily worksheets while keeping `C–F` physically empty (`None`). Publish final `TO`, `TIME (HRS)`, `TOTAL TRIP KM`, and `TOTAL DISEL` ONLY on the verified Gate IN date worksheet.
- **Exact Operational Statuses:** `WAIT FOR LOADING`, `LOAD TRANSIT`, `WAIT FOR UNLOADING`, `UNLOAD TRANSIT`, `TRIP COMPLETED`, `STATUS UNVERIFIED`. Strict cutoff boundaries (`23:59:59 IST` for past dates) with zero future-location leakage.
- **Telemetry Extraction & Completeness:** Clear default "Today" telemetry before requesting `"Last 7 days"`, attach response listeners before vehicle selection, wait for a `2.5s` quiet-settle period so chunked telemetry responses never truncate trailing events, verify actual HTTP 200 API responses, and use adaptive multi-segment lookback.
- **Dwell-Verified Unloading Detection:** Identify unloading hubs strictly from Fleet Edge GPS trajectories requiring `>= 2.0h` stationary dwell within `500m` at a hub `>= 15 km` from the loading plant (never using farthest point alone, never altering Gate OUT/IN or KM/diesel).
- **Mandatory Independent Physical Excel Audit & Overlap Prevention:** NEVER report production totals solely from in-memory counters or DB queries. Every historical run MUST deduplicate overlapping physical trips via `resolve_overlapping_trips()`, physically reopen the saved workbook via `audit_physical_historical_workbook()`, compute all totals directly from saved Excel cells, and FAIL acceptance if `blank_status_rows > 0` or `overlapping_trips > 0`.
