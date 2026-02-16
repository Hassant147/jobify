from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import JobRecord, SourceType
from database import store_job


def test_store_minimal_job_preserves_existing_full_job(monkeypatch) -> None:
    payload = JobRecord(
        title="Job Advertisement",
        source_link="https://example.gov.pk/jobs/full-preserve",
        source_type=SourceType.OFFICIAL_WEBSITE,
        raw_text="Basic collector text",
        is_minimal=True,
    )

    monkeypatch.setattr(
        store_job,
        "get_existing_job_state",
        lambda _source_link: store_job.ExistingJobState(
            source_link=payload.source_link,
            content_hash="existing-hash",
            is_minimal=False,
        ),
    )

    update_calls: list[str] = []

    def _fake_update_existing_full_job_with_minimal(normalized):
        update_calls.append(str(normalized.get("source_link")))
        return True, "postgres"

    monkeypatch.setattr(
        store_job,
        "_update_existing_full_job_with_minimal",
        _fake_update_existing_full_job_with_minimal,
    )
    monkeypatch.setattr(
        store_job,
        "_store_job_internal",
        lambda payload, canonical_cache=None: (_ for _ in ()).throw(AssertionError("unexpected upsert")),
    )

    result = store_job.store_minimal_job(payload)

    assert result["success"] is True
    assert result["inserted"] is False
    assert result["backend"] == "postgres"
    assert result["preserved_full"] is True
    assert update_calls == [payload.source_link]


def test_minimal_preserve_postgres_update_handles_null_raw_text(monkeypatch) -> None:
    executed: dict[str, object] = {}

    class _FakeCursor:
        rowcount = 1

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, sql, payload):
            executed["sql"] = sql
            executed["payload"] = payload

        def fetchone(self):
            return ("https://example.gov.pk/jobs/full-preserve",)

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            executed["committed"] = True

        def rollback(self):
            executed["rolled_back"] = True

        def close(self):
            executed["closed"] = True

    monkeypatch.setattr(
        store_job,
        "settings",
        SimpleNamespace(
            has_postgres_url=True,
            http_max_retries=0,
        ),
    )
    monkeypatch.setattr(store_job, "get_db_connection", lambda: _FakeConn())

    ok = store_job._update_existing_full_job_with_minimal_via_postgres(
        {
            "source_link": "https://example.gov.pk/jobs/full-preserve",
            "raw_text": None,
            "content_hash": None,
            "last_seen_at": datetime.now(timezone.utc),
            "title": "Should not be part of SQL payload",
        }
    )

    assert ok is True
    assert executed["sql"] == store_job.UPDATE_JOB_FROM_MINIMAL_SQL
    assert "BTRIM((%(raw_text)s)::text)" in store_job.UPDATE_JOB_FROM_MINIMAL_SQL
    assert "WHERE source_link = (%(source_link)s)::text" in store_job.UPDATE_JOB_FROM_MINIMAL_SQL
    payload = executed["payload"]
    assert isinstance(payload, dict)
    assert set(payload.keys()) == {"source_link", "raw_text", "content_hash", "last_seen_at"}
    assert payload["source_link"] == "https://example.gov.pk/jobs/full-preserve"
    assert payload["raw_text"] is None
    assert payload["content_hash"] is None
