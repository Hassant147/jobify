from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.store_job import normalize_job_payload
from processor.minimal_job import build_minimal_job_from_artifact


def test_title_extraction_fallback_uses_first_headline_line() -> None:
    artifact = {
        "source_link": "https://example.gov.pk/jobs/alpha",
        "raw_text": "Punjab Public Service Commission Jobs 2026\nApply online now.",
        "registry_kind": "jobs_portal",
    }

    record = build_minimal_job_from_artifact(artifact)

    assert record.title == "Punjab Public Service Commission Jobs 2026"
    assert record.is_minimal is True
    assert record.extraction_error is True


def test_deadline_parse_sets_status_via_normalization() -> None:
    artifact = {
        "source_link": "https://example.gov.pk/jobs/beta",
        "raw_text": "Applications are open. Deadline: 31-12-2099.",
        "registry_kind": "jobs_portal",
    }

    record = build_minimal_job_from_artifact(artifact)
    normalized = normalize_job_payload(record)

    assert record.deadline == "2099-12-31"
    assert normalized["status"] == "active"
