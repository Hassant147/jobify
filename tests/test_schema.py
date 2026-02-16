import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.store_job import SCHEMA_KEYS, normalize_job_payload


def test_normalize_job_payload_includes_all_schema_keys() -> None:
    payload = {
        "source_link": "https://example.gov.pk/jobs/1",
        "source_type": "official_website",
        "raw_text": "Assistant Director (IT)",
    }

    normalized = normalize_job_payload(payload)

    for key in SCHEMA_KEYS:
        assert key in normalized


def test_normalize_job_payload_sets_safe_defaults() -> None:
    payload = {"source_link": "https://example.gov.pk/jobs/2", "source_type": "official_website"}
    normalized = normalize_job_payload(payload)

    assert normalized["title"] == "Unknown Title"
    assert normalized["language"] == "en"
    assert normalized["raw_text"] == ""
    assert normalized["extraction_error"] is False


def test_normalize_job_payload_falls_back_to_allowed_source_type() -> None:
    payload = {
        "source_link": "https://example.gov.pk/jobs/3",
        "source_type": "invalid_source_type",
    }
    normalized = normalize_job_payload(payload)

    assert normalized["source_type"] == "aggregator"
