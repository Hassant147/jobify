from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from processor.text_cleaner import clean_html_to_text, truncate_for_llm

_HEC_KEYWORDS = (
    "job",
    "jobs",
    "vacancy",
    "vacancies",
    "career",
    "careers",
    "recruitment",
    "position",
    "positions",
    "advertisement",
    "apply",
)


def _listing_text(anchor) -> str:
    for tag_name in ("tr", "li", "article", "section", "div"):
        parent = anchor.find_parent(tag_name)
        if parent is not None:
            return truncate_for_llm(clean_html_to_text(str(parent)), max_chars=1200)
    return truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=1200)


def _looks_like_job_link(text: str, url: str) -> bool:
    combined = f"{text} {url}".lower()
    return any(keyword in combined for keyword in _HEC_KEYWORDS)


class HECSpider(BaseCrawler):
    source_name = "hec"
    seed_urls = [
        "https://careers.hec.gov.pk/",
        "https://www.hec.gov.pk/english/Pages/Home.aspx",
    ]
    ministry_default = "Higher Education Commission"

    def crawl(self) -> list[JobCandidate]:
        try:
            limit = max(1, int(getattr(self, "max_candidates", 25)))
            candidates: list[JobCandidate] = []
            seen_links: set[str] = set()

            for seed_url in self.seed_urls:
                response = self.fetch(seed_url)
                if response is None:
                    continue

                soup = BeautifulSoup(response.text, "lxml")
                page_url = response.url or seed_url

                for anchor in soup.select("a[href]"):
                    href = (anchor.get("href") or "").strip()
                    if not href:
                        continue

                    full_link = urljoin(page_url, href)
                    if not full_link.startswith("http") or full_link in seen_links:
                        continue

                    title_text = truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=240)
                    snippet = _listing_text(anchor)
                    if not _looks_like_job_link(title_text or snippet, full_link):
                        continue

                    raw_text = snippet or title_text
                    if not raw_text:
                        continue

                    candidates.append(
                        JobCandidate(
                            source_link=full_link,
                            source_type=SourceType.OFFICIAL_WEBSITE,
                            content_type=ContentType.TEXT,
                            raw_text=raw_text,
                            title_hint=(title_text or raw_text)[:120],
                            ministry_hint=self.ministry_default,
                        )
                    )
                    seen_links.add(full_link)

                    if len(candidates) >= limit:
                        self.logger.info("HEC spider collected %s candidates", len(candidates))
                        return candidates

            self.logger.info("HEC spider collected %s candidates", len(candidates))
            return candidates
        except Exception:
            self.logger.exception("HEC spider failed")
            return []
