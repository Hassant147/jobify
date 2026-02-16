from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.discover import DiscoveryResumeCache, DomainDiscoverer
from discovery.seeds import SeedEntry


class _FakeResponse:
    def __init__(self, url: str, html: str) -> None:
        self.url = url
        self.text = html
        self.headers = {"content-type": "text/html; charset=utf-8"}
        self.status_code = 200


def _seed(url: str) -> SeedEntry:
    return SeedEntry(url=url, seed_source="seed:test", seed_type="portal")


def test_discovery_cache_skips_seen_url_on_second_run(tmp_path: Path) -> None:
    cache_path = tmp_path / "discovery_cache.json"
    seeds = [_seed("https://example.gov.pk/jobs")]

    cache_run1 = DiscoveryResumeCache.load(cache_path=cache_path)
    discoverer_run1 = DomainDiscoverer(
        seeds=seeds,
        max_domains=1,
        max_pages_per_domain=1,
        disable_network=False,
        cache=cache_run1,
    )
    discoverer_run1.robots.can_fetch = lambda _url: True  # type: ignore[method-assign]

    run1_fetches: list[str] = []

    def _fake_get_run1(url: str, raise_for_status: bool = True):  # noqa: ARG001
        run1_fetches.append(url)
        return _FakeResponse(
            url=url,
            html="""<html><body><a href='/jobs/apply'>Apply</a></body></html>""",
        )

    discoverer_run1.fetcher.get = _fake_get_run1  # type: ignore[method-assign]
    discoverer_run1.discover()

    assert len(run1_fetches) == 1
    assert cache_path.exists()

    cache_run2 = DiscoveryResumeCache.load(cache_path=cache_path)
    discoverer_run2 = DomainDiscoverer(
        seeds=seeds,
        max_domains=1,
        max_pages_per_domain=1,
        disable_network=False,
        cache=cache_run2,
    )
    discoverer_run2.robots.can_fetch = lambda _url: True  # type: ignore[method-assign]

    run2_fetches: list[str] = []

    def _fake_get_run2(url: str, raise_for_status: bool = True):  # noqa: ARG001
        run2_fetches.append(url)
        return _FakeResponse(
            url=url,
            html="""<html><body><a href='/jobs/apply'>Apply</a></body></html>""",
        )

    discoverer_run2.fetcher.get = _fake_get_run2  # type: ignore[method-assign]
    discovered_run2 = discoverer_run2.discover()

    assert run2_fetches == []
    assert discovered_run2 == []
