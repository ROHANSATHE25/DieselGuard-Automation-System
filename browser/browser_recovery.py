"""Targeted browser recovery with bounded retries and circuit breaker (Section 22)."""

from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

from browser.session_manager import SessionManager

logger = logging.getLogger("dieselguard.recovery")
T = TypeVar("T")


class CircuitBreakerOpenError(RuntimeError):
    """Raised when consecutive systemic failures exceed the circuit breaker threshold."""


class BrowserRecovery:
    def __init__(self, session_manager: SessionManager, circuit_breaker_threshold: int = 5) -> None:
        self.session_manager = session_manager
        self.circuit_breaker_threshold = circuit_breaker_threshold
        self.consecutive_failures = 0

    def record_success(self) -> None:
        self.consecutive_failures = 0

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.circuit_breaker_threshold:
            raise CircuitBreakerOpenError(
                f"Circuit breaker tripped after {self.consecutive_failures} consecutive systemic failures."
            )

    def restart_browser(self) -> None:
        logger.warning("Restarting dedicated DieselGuard browser context for recovery.")
        self.session_manager.stop()
        time.sleep(1.5)
        self.session_manager.start()

    def run_with_backoff(self, fn: Callable[[], T], max_attempts: int = 3, base_delay: float = 1.5) -> T:
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                result = fn()
                self.record_success()
                return result
            except Exception as exc:
                last_exc = exc
                logger.warning("Attempt %d/%d failed: %s", attempt + 1, max_attempts, exc)
                if attempt + 1 < max_attempts:
                    time.sleep(base_delay * (2**attempt))
        self.record_failure()
        assert last_exc is not None
        raise last_exc
