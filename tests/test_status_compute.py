from __future__ import annotations

from datetime import date

from core.status import compute_status


def test_deadline_before_today_is_expired() -> None:
    status, expired_at = compute_status(deadline=date(2026, 2, 14), now_date=date(2026, 2, 15))
    assert status == "expired"
    assert expired_at is not None


def test_deadline_equal_or_after_today_is_active() -> None:
    status_equal, expired_equal = compute_status(deadline=date(2026, 2, 15), now_date=date(2026, 2, 15))
    assert status_equal == "active"
    assert expired_equal is None

    status_after, expired_after = compute_status(deadline=date(2026, 2, 16), now_date=date(2026, 2, 15))
    assert status_after == "active"
    assert expired_after is None


def test_none_deadline_is_unknown() -> None:
    status, expired_at = compute_status(deadline=None, now_date=date(2026, 2, 15))
    assert status == "unknown"
    assert expired_at is None
