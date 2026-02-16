from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import store_job


def _sample_payload() -> dict[str, str]:
    return {
        "source_link": "https://example.gov.pk/jobs/123",
        "source_type": "official_website",
        "raw_text": "Assistant Director IT",
        "title": "Assistant Director",
    }


class _FakeSupabaseTable:
    def __init__(self, should_raise: bool = False) -> None:
        self.should_raise = should_raise
        self.upsert_calls: list[dict] = []
        self.on_conflicts: list[str] = []

    def upsert(self, payload: dict, on_conflict: str):
        self.upsert_calls.append(payload)
        self.on_conflicts.append(on_conflict)
        return self

    def execute(self):
        if self.should_raise:
            raise RuntimeError("supabase upsert failed")
        return {"data": []}


class _FakeSupabaseClient:
    def __init__(self, table: _FakeSupabaseTable) -> None:
        self._table = table

    def table(self, name: str) -> _FakeSupabaseTable:
        assert name == "jobs"
        return self._table


class _FakeCursor:
    def __init__(self, calls: dict[str, int]) -> None:
        self.calls = calls

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, _sql: str, _params: dict) -> None:
        self.calls["execute"] += 1

    def fetchone(self) -> tuple[bool]:
        return (True,)


class _FakeConnection:
    def __init__(self, calls: dict[str, int]) -> None:
        self.calls = calls

    def cursor(self) -> _FakeCursor:
        self.calls["cursor"] += 1
        return _FakeCursor(self.calls)

    def commit(self) -> None:
        self.calls["commit"] += 1

    def rollback(self) -> None:
        self.calls["rollback"] += 1

    def close(self) -> None:
        self.calls["close"] += 1


def test_postgres_is_preferred_when_db_url_is_available(monkeypatch) -> None:
    monkeypatch.setattr(
        store_job,
        "settings",
        SimpleNamespace(has_supabase_sdk=True, has_postgres_url=True, http_max_retries=0),
    )

    table = _FakeSupabaseTable(should_raise=False)
    monkeypatch.setattr(store_job, "_get_supabase_client", lambda: _FakeSupabaseClient(table))
    monkeypatch.setattr(store_job, "get_or_create_canonical_id", lambda *args, **kwargs: None)
    calls = {"cursor": 0, "execute": 0, "commit": 0, "rollback": 0, "close": 0}
    monkeypatch.setattr(store_job, "get_db_connection", lambda: _FakeConnection(calls))

    success, inserted, backend = store_job._store_job_internal(_sample_payload())

    assert success is True
    assert inserted is True
    assert backend == "postgres"
    assert calls["cursor"] == 1
    assert calls["execute"] == 1
    assert calls["commit"] == 1
    assert calls["rollback"] == 0
    assert calls["close"] == 1
    assert table.upsert_calls == []


def test_postgres_failure_calls_supabase_fallback_when_sdk_available(monkeypatch) -> None:
    monkeypatch.setattr(
        store_job,
        "settings",
        SimpleNamespace(has_supabase_sdk=True, has_postgres_url=True, http_max_retries=0),
    )

    table = _FakeSupabaseTable(should_raise=False)
    monkeypatch.setattr(store_job, "_get_supabase_client", lambda: _FakeSupabaseClient(table))
    monkeypatch.setattr(store_job, "get_or_create_canonical_id", lambda *args, **kwargs: None)

    def _failing_db_connection():
        raise RuntimeError("postgres unavailable")

    monkeypatch.setattr(store_job, "get_db_connection", _failing_db_connection)

    success, inserted, backend = store_job._store_job_internal(_sample_payload())

    assert success is True
    assert inserted is None
    assert backend == "supabase_sdk"
    assert len(table.upsert_calls) == 1
    assert table.on_conflicts == ["source_link"]
