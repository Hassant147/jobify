from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.enable_top import DEFAULT_ALLOWED_KINDS, enable_top_sources


def _base_source(
    source_id: str,
    *,
    score: float,
    kind: str,
    discovered: bool = True,
    enabled: bool = False,
    notes: str = "",
) -> dict[str, object]:
    return {
        "id": source_id,
        "name": source_id,
        "base_url": f"https://{source_id}.example.com/",
        "listing_url": f"https://{source_id}.example.com/jobs",
        "enabled": enabled,
        "discovered": discovered,
        "confidence_score": score,
        "kind": kind,
        "notes": notes,
    }


def test_enable_top_never_enables_tenders_even_if_kind_filter_includes_it() -> None:
    sources = [
        _base_source("regular", score=0.95, kind="jobs_portal"),
        _base_source("tender", score=0.99, kind="tenders"),
    ]

    summary = enable_top_sources(
        sources,
        min_score=0.90,
        limit=10,
        allowed_kinds={"jobs_portal", "tenders"},
        apply_changes=True,
    )

    regular = next(item for item in sources if item["id"] == "regular")
    tender = next(item for item in sources if item["id"] == "tender")
    assert regular["enabled"] is True
    assert tender["enabled"] is False
    assert summary["skipped_tenders"] == 1


def test_enable_top_never_enables_robots_blocked_notes() -> None:
    sources = [
        _base_source("robots", score=0.99, kind="jobs_portal", notes="Robots Blocked by robots.txt"),
        _base_source("ok", score=0.97, kind="jobs_portal"),
    ]

    summary = enable_top_sources(
        sources,
        min_score=0.90,
        limit=10,
        allowed_kinds=set(DEFAULT_ALLOWED_KINDS),
        apply_changes=True,
    )

    robots = next(item for item in sources if item["id"] == "robots")
    ok = next(item for item in sources if item["id"] == "ok")
    assert robots["enabled"] is False
    assert ok["enabled"] is True
    assert summary["skipped_notes"] == 1


def test_enable_top_selects_highest_confidence_up_to_limit() -> None:
    sources = [
        _base_source("a", score=0.99, kind="jobs_portal"),
        _base_source("b", score=0.95, kind="careers_page"),
        _base_source("c", score=0.93, kind="psc_listings"),
    ]

    summary = enable_top_sources(
        sources,
        min_score=0.90,
        limit=2,
        allowed_kinds=set(DEFAULT_ALLOWED_KINDS),
        apply_changes=True,
    )

    by_id = {str(item["id"]): item for item in sources}
    assert by_id["a"]["enabled"] is True
    assert by_id["b"]["enabled"] is True
    assert by_id["c"]["enabled"] is False
    assert by_id["a"]["max_candidates"] == 20
    assert by_id["b"]["max_candidates"] == 20
    assert summary["selected"] == 2


def test_enable_top_preserves_existing_enabled_sources() -> None:
    sources = [
        _base_source("already-enabled", score=0.20, kind="jobs_portal", enabled=True),
        _base_source("newly-enabled", score=0.94, kind="jobs_portal", enabled=False),
    ]
    sources[0]["max_candidates"] = 55

    summary = enable_top_sources(
        sources,
        min_score=0.90,
        limit=10,
        allowed_kinds=set(DEFAULT_ALLOWED_KINDS),
        apply_changes=True,
    )

    existing = next(item for item in sources if item["id"] == "already-enabled")
    new_item = next(item for item in sources if item["id"] == "newly-enabled")
    assert existing["enabled"] is True
    assert existing["max_candidates"] == 55
    assert new_item["enabled"] is True
    assert summary["selected"] == 1
