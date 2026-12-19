# Engineering Decision Log — DieselGuard

## EDL-001: Dedicated Playwright Persistent Context
- **Decision**: Use `launch_persistent_context` in `runtime/browser_profile/` instead of attaching to Brave or reusing `DieselTrack_Pro` extensions.
- **Rationale**: Absolute project isolation, no Native Messaging Bridge dependency, clean session recovery.

## EDL-002: Atomic Progressive Excel Publication + Readback
- **Decision**: Save to temp `.xlsx` in same directory, validate openability, `os.replace` atomically, then physically reopen and reconcile cells.
- **Rationale**: Prevents corrupted workbooks and guarantees Excel lock resilience via SQLite publication queue.
