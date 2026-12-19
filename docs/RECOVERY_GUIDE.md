# Recovery Guide — DieselGuard

- **Session Expired**: Browser pauses safely with `AUTHENTICATION_REQUIRED`. Complete authorized login/MFA in the open Chromium window; automation resumes from the last verified checkpoint.
- **Excel File Locked**: Close `TRACKING DIESEL.xlsx` in Excel. Pending verified trips remain safely in SQLite and are automatically published on the next flush or restart.
- **Crash / Power Failure**: Relaunch `DieselGuard` and click **Start Tracking** (or **Retry Failed Vehicles**). Completed stages and committed trips are preserved in `runtime/database/dieselguard.db`.
