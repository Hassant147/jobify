from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from crawlers.newspaper_ads_spider import NewspaperAdsSpider
from core.models import SourceType


class _FakeResponse:
    def __init__(self, url: str, status_code: int, text: str = "") -> None:
        self.url = url
        self.status_code = status_code
        self.text = text


def test_newspaper_spider_skips_403_without_crashing(monkeypatch) -> None:
    source_entry = SimpleNamespace(
        id="dawn-epaper-jobs",
        name="Dawn Epaper Jobs",
        base_url="https://epaper.dawn.com/",
        listing_url="https://epaper.dawn.com/",
        source_type=SourceType.AGGREGATOR,
    )

    spider = NewspaperAdsSpider(source_entry=source_entry)
    spider.max_retries = 0

    monkeypatch.setattr(
        spider.session,
        "get",
        lambda *args, **kwargs: _FakeResponse(url=source_entry.listing_url, status_code=403),  # noqa: ARG005
    )

    candidates = spider.crawl()
    assert candidates == []

