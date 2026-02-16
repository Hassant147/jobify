from __future__ import annotations

from datetime import date, datetime, time, timezone


def compute_status(deadline: date | None, now_date: date) -> tuple[str, datetime | None]:
    """Compute job status and optional expired_at timestamp."""
    if deadline is None:
        return "unknown", None
    if deadline < now_date:
        expired_at = datetime.combine(now_date, time.min, tzinfo=timezone.utc)
        return "expired", expired_at
    return "active", None
