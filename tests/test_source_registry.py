from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import SourceType
from crawlers.base import BaseCrawler
from runner.run_all import build_crawler_run_plan, select_crawlers_from_registry
from runner.source_registry import SourceRegistryEntry, SourceRegistryError, load_source_registry, select_sources_for_profile


class _EnabledCrawler(BaseCrawler):
    source_name = "enabled"

    def crawl(self):
        return []


class _DisabledCrawler(BaseCrawler):
    source_name = "disabled"

    def crawl(self):
        return []


_EnabledCrawler.__module__ = "crawlers.enabled_spider"
_DisabledCrawler.__module__ = "crawlers.disabled_spider"


class _NjpCrawler(BaseCrawler):
    source_name = "njp"

    def crawl(self):
        return []


class _FpscCrawler(BaseCrawler):
    source_name = "fpsc"

    def crawl(self):
        return []


class _PpscCrawler(BaseCrawler):
    source_name = "ppsc"

    def crawl(self):
        return []


class _GenericJobsCrawler(BaseCrawler):
    source_name = "generic_jobs"

    def crawl(self):
        return []


_NjpCrawler.__module__ = "crawlers.njp_spider"
_FpscCrawler.__module__ = "crawlers.fpsc_spider"
_PpscCrawler.__module__ = "crawlers.ppsc_spider"
_GenericJobsCrawler.__module__ = "crawlers.generic_jobs_spider"


def test_source_registry_loads_default_file() -> None:
    entries = load_source_registry()

    required_ids = {
        "njp",
        "fpsc",
        "ppsc",
        "spsc",
        "kppsc",
        "bpsc",
        "punjab-job-portal",
        "hec",
        "wapda",
        "ogdcl",
        "nadra",
    }
    loaded_ids = {entry.id for entry in entries}

    assert required_ids.issubset(loaded_ids)
    assert all(entry.base_url.startswith("http") for entry in entries)

    by_id = {entry.id: entry for entry in entries}
    assert by_id["ppsc"].requires_playwright is True
    assert by_id["ppsc"].verify_ssl is True
    assert by_id["ppsc"].max_candidates == 25


def test_source_registry_invalid_schema_raises_clear_error(tmp_path: Path) -> None:
    bad_registry = tmp_path / "bad_sources.json"
    bad_registry.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "id": "invalid",
                        "name": "Invalid Source"
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(SourceRegistryError, match="Invalid source registry schema"):
        load_source_registry(path=bad_registry)


def test_source_registry_invalid_optional_field_raises_clear_error(tmp_path: Path) -> None:
    bad_registry = tmp_path / "bad_optional.json"
    bad_registry.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "id": "sample",
                        "name": "Sample Source",
                        "base_url": "https://sample.example.com/",
                        "enabled": True,
                        "crawler_module": "sample_spider",
                        "source_type": "official_website",
                        "max_candidates": 0,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(SourceRegistryError, match="Invalid source registry schema"):
        load_source_registry(path=bad_registry)


def test_disabled_sources_are_skipped_by_runner_selection() -> None:
    registry = [
        SourceRegistryEntry(
            id="enabled-source",
            name="Enabled Source",
            base_url="https://enabled.example.com/",
            enabled=True,
            crawler_module="enabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
        ),
        SourceRegistryEntry(
            id="disabled-source",
            name="Disabled Source",
            base_url="https://disabled.example.com/",
            enabled=False,
            crawler_module="disabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
        ),
    ]

    selected, source_mapping = select_crawlers_from_registry(
        discovered=[_EnabledCrawler, _DisabledCrawler],
        registry_sources=registry,
    )

    assert selected == [_EnabledCrawler]
    assert list(source_mapping.keys()) == [_EnabledCrawler.__name__]
    assert source_mapping[_EnabledCrawler.__name__].id == "enabled-source"


def test_discovered_source_defaults_to_generic_crawler_when_missing_module() -> None:
    entry = SourceRegistryEntry(
        id="disc-example",
        name="Example Careers",
        base_url="https://example.gov.pk/",
        listing_url="https://example.gov.pk/careers",
        enabled=False,
        crawler_module=None,
        source_type=SourceType.OFFICIAL_WEBSITE,
        discovered=True,
        kind="careers_page",
    )

    assert entry.crawler_module == "crawlers.generic_jobs_spider"


def test_hourly_fast_profile_selects_enabled_high_or_hourly_profile_entries() -> None:
    entries = [
        SourceRegistryEntry(
            id="high-enabled",
            name="High Enabled",
            base_url="https://high.example.com/",
            enabled=True,
            crawler_module="enabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
            priority="high",
        ),
        SourceRegistryEntry(
            id="hourly-enabled",
            name="Hourly Enabled",
            base_url="https://hourly.example.com/",
            enabled=True,
            crawler_module="enabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
            profiles=["hourly_fast"],
        ),
        SourceRegistryEntry(
            id="daily-only",
            name="Daily Only",
            base_url="https://daily.example.com/",
            enabled=True,
            crawler_module="enabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
            profiles=["daily_full"],
        ),
        SourceRegistryEntry(
            id="disabled-high",
            name="Disabled High",
            base_url="https://disabled.example.com/",
            enabled=False,
            crawler_module="enabled_spider",
            source_type=SourceType.OFFICIAL_WEBSITE,
            priority="high",
        ),
    ]

    selected, meta = select_sources_for_profile(entries, profile="hourly_fast")
    selected_ids = [entry.id for entry in selected]

    assert selected_ids == ["high-enabled", "hourly-enabled"]
    assert meta["profile"] == "hourly_fast"
    assert "priority_high" in str(meta["rule"])


def test_hourly_fast_profile_includes_all_target_portals_with_valid_run_plan() -> None:
    entries = load_source_registry()
    selected, meta = select_sources_for_profile(entries, profile="hourly_fast")
    selected_ids = {entry.id for entry in selected}
    expected_ids = {
        "njp",
        "fpsc",
        "ppsc",
        "spsc",
        "kppsc",
        "bpsc",
        "punjab-job-portal",
    }

    assert meta["profile"] == "hourly_fast"
    assert selected_ids == expected_ids
    assert len(selected) == 7

    discovered = [_NjpCrawler, _FpscCrawler, _PpscCrawler, _GenericJobsCrawler]
    run_plan = build_crawler_run_plan(discovered=discovered, registry_sources=selected)
    run_plan_ids = [source.id for _crawler, source in run_plan]

    assert len(run_plan_ids) == 7
    assert set(run_plan_ids) == expected_ids
