from __future__ import annotations

import threading
import time

from core.config import settings


class RateThrottle:
    """Simple token-interval throttler for rate-limited operations."""

    def __init__(self, max_per_minute: int) -> None:
        if max_per_minute <= 0:
            raise ValueError("max_per_minute must be > 0")

        self.max_per_minute = max_per_minute
        self.interval_seconds = 60.0 / max_per_minute
        self._lock = threading.Lock()
        self._last_run = 0.0

    def wait_for_slot(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_run
            wait_for = self.interval_seconds - elapsed
            if wait_for > 0:
                time.sleep(wait_for)
            self._last_run = time.monotonic()


groq_rpm_throttle = RateThrottle(max_per_minute=settings.groq_rpm_limit)
job_processing_throttle = RateThrottle(max_per_minute=10)
