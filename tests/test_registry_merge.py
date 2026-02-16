from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.output import merge_registry_sources


def test_discovered_merge_keeps_manual_sources_and_updates_discovered() -> None:
    existing_sources = [
        {
            "id": "fpsc",
            "name": "Federal Public Service Commission",
            "base_url": "https://www.fpsc.gov.pk/",
            "listing_url": "",
            "enabled": True,
            "crawler_module": "fpsc_spider",
            "source_type": "official_website",
            "discovered": False,
            "notes": "Manual source",
        },
        {
            "id": "disc-careers-example",
            "name": "Example Jobs",
            "base_url": "https://example.gov.pk/",
            "listing_url": "https://example.gov.pk/jobs",
            "enabled": False,
            "crawler_module": "crawlers.generic_jobs_spider",
            "source_type": "official_website",
            "discovered": True,
            "confidence_score": 0.51,
            "category": "official_gov_domain",
            "kind": "careers_page",
            "seed_source": "old-seed",
            "notes": "Previously discovered",
        },
    ]

    discovered_candidates = [
        {
            "listing_url": "https://example.gov.pk/jobs",
            "name": "Example Jobs Portal",
            "confidence_score": 0.84,
            "category": "official_gov_domain",
            "kind": "jobs_portal",
            "seed_source": "new-seed",
            "notes": "seed_type=portal",
            "base_domain": "example.gov.pk",
        },
        {
            "listing_url": "https://www.fpsc.gov.pk/jobs/gr",
            "name": "FPSC Jobs",
            "confidence_score": 0.91,
            "category": "official_gov_domain",
            "kind": "psc_listings",
            "seed_source": "new-seed",
            "notes": "seed_type=psc",
            "base_domain": "www.fpsc.gov.pk",
        },
    ]

    merged = merge_registry_sources(
        existing_sources=existing_sources,
        discovered_candidates=discovered_candidates,
        threshold=0.72,
    )

    assert len(merged) == 2
    manual = next(item for item in merged if item["id"] == "fpsc")
    assert manual["crawler_module"] == "fpsc_spider"
    assert manual["enabled"] is True
    assert manual["discovered"] is True
    assert manual["listing_url"] == "https://www.fpsc.gov.pk/jobs/gr"
    assert "Manual source" in manual["notes"]

    updated_discovered = next(item for item in merged if item.get("listing_url") == "https://example.gov.pk/jobs")
    assert updated_discovered["confidence_score"] == 0.84
    assert updated_discovered["kind"] == "jobs_portal"
    assert updated_discovered["seed_source"] == "new-seed"
    assert "Previously discovered" in updated_discovered["notes"]
