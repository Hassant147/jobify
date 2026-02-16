from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from crawlers.fpsc_spider import FPSCSpider, _is_allowed_fpsc_category_link


def test_fpsc_seed_urls_use_valid_category_pages() -> None:
    assert FPSCSpider.seed_urls == [
        "https://www.fpsc.gov.pk/category/general-recruitment",
        "https://www.fpsc.gov.pk/category/consolidated-advertisement",
    ]
    assert all("/jobs/gr" not in url for url in FPSCSpider.seed_urls)


def test_fpsc_link_filter_rejects_junk_links() -> None:
    assert _is_allowed_fpsc_category_link("https://online.fpsc.gov.pk/") is False
    assert (
        _is_allowed_fpsc_category_link("https://www.fpsc.gov.pk/category/general-recruitment#services-section")
        is False
    )
    assert _is_allowed_fpsc_category_link("https://www.fpsc.gov.pk/category/final-result-advertisement-01-2026") is False
    assert _is_allowed_fpsc_category_link("https://www.fpsc.gov.pk/category/consolidated-advertisement-01-2026") is True
