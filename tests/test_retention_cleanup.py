from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import retention_cleanup


class _FakeCursor:
    def __init__(self, state: dict[str, int]) -> None:
        self.state = state
        self._rows: list[tuple[str, int]] = []
        self.rowcount = 0

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, sql: str, _params: dict) -> None:
        normalized_sql = " ".join(sql.lower().split())
        if normalized_sql.startswith("select content_type, count(*)::bigint"):
            self._rows = [("html", 2), ("pdf", 1)]
            return
        if normalized_sql.startswith("delete from public.artifacts"):
            self.state["delete_calls"] += 1
            self.rowcount = 3
            return
        raise AssertionError(f"Unexpected SQL: {sql}")

    def fetchall(self) -> list[tuple[str, int]]:
        return list(self._rows)


class _FakeConnection:
    def __init__(self, state: dict[str, int]) -> None:
        self.state = state

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.state)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_retention_cleanup_dry_run_does_not_delete(monkeypatch) -> None:
    state = {"delete_calls": 0}
    monkeypatch.setattr(
        retention_cleanup,
        "settings",
        SimpleNamespace(has_postgres_url=True, has_supabase_sdk=False),
    )
    monkeypatch.setattr(retention_cleanup, "get_db_connection", lambda: _FakeConnection(state))

    summary = retention_cleanup.cleanup_artifacts(days=30, dry_run=True)

    assert summary.matched_total == 3
    assert summary.deleted_total == 0
    assert summary.matched_by_content_type == {"html": 2, "pdf": 1}
    assert state["delete_calls"] == 0

