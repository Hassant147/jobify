from __future__ import annotations

import sys
from pathlib import Path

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
