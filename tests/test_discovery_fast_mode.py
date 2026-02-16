from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.discover import DomainDiscoverer
from discovery.seeds import SeedEntry


def _seed() -> SeedEntry:
    return SeedEntry(url="https://example.gov.pk/", seed_source="seed:test", seed_type="portal")


def test_fast_mode_only_follows_job_like_urls() -> None:
    discoverer = DomainDiscoverer(
        seeds=[_seed()],
        max_domains=1,
        max_pages_per_domain=5,
        disable_network=True,
        follow_job_like_links_only=True,
        cache=None,
    )

    html = """
    <html><body>
      <a href="/jobs/list">Jobs</a>
      <a href="/careers">Careers</a>
      <a href="/hr/openings">HR Openings</a>
      <a href="/about">About</a>
      <a href="/media">Media</a>
    </body></html>
    """
    links = discoverer._extract_links(  # noqa: SLF001
        html=html,
        current_url="https://example.gov.pk/",
        domain="example.gov.pk",
    )

    assert "https://example.gov.pk/jobs/list" in links
    assert "https://example.gov.pk/careers" in links
    assert "https://example.gov.pk/hr/openings" in links
    assert "https://example.gov.pk/about" not in links
    assert "https://example.gov.pk/media" not in links


def test_deep_mode_keeps_non_job_links() -> None:
    discoverer = DomainDiscoverer(
        seeds=[_seed()],
        max_domains=1,
        max_pages_per_domain=5,
        disable_network=True,
        follow_job_like_links_only=False,
        cache=None,
    )

    html = """
    <html><body>
      <a href="/jobs/list">Jobs</a>
      <a href="/about">About</a>
    </body></html>
    """
    links = discoverer._extract_links(  # noqa: SLF001
        html=html,
        current_url="https://example.gov.pk/",
        domain="example.gov.pk",
    )

    assert "https://example.gov.pk/jobs/list" in links
    assert "https://example.gov.pk/about" in links
