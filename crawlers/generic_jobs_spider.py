from __future__ import annotations

from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from discovery.heuristics import is_job_like, is_tender_like
from processor.text_cleaner import clean_html_to_text, truncate_for_llm


def _snippet_from_anchor(anchor) -> str:
    for tag_name in ("li", "tr", "article", "section", "div"):
        parent = anchor.find_parent(tag_name)
        if parent is not None:
            return truncate_for_llm(clean_html_to_text(str(parent)), max_chars=1200)
    return truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=1200)


def _is_job_like(anchor_text: str, href: str) -> bool:
    lowered = f"{anchor_text} {href}".lower()
    if is_tender_like(lowered):
        return False
    return is_job_like(lowered)


class GenericJobsSpider(BaseCrawler):
    source_name = "generic_jobs"

    def __init__(self, source_entry=None, source=None) -> None:
        super().__init__()
        self.source_entry = source_entry or source
        if self.source_entry is not None and getattr(self.source_entry, "id", None):
            self.source_name = str(self.source_entry.id)

    def crawl(self) -> list[JobCandidate]:
        if self.source_entry is None:
            self.logger.warning("GenericJobsSpider started without source entry; returning no candidates")
            return []

        start_url = getattr(self.source_entry, "listing_url", None) or getattr(self.source_entry, "base_url", None)
        if not start_url:
            self.logger.warning("GenericJobsSpider source has no start URL | source=%s", self.source_name)
            return []

        response = self.fetch(start_url)
        if response is None:
            return []

        soup = BeautifulSoup(response.text or "", "lxml")
        page_url = response.url or start_url
        page_domain = urlparse(page_url).netloc.lower()
        limit = max(1, int(getattr(self, "max_candidates", 25)))
        seen: set[str] = set()
        candidates: list[JobCandidate] = []
        source_type = getattr(self.source_entry, "source_type", SourceType.OFFICIAL_WEBSITE)

        for anchor in soup.select("a[href]"):
            href = (anchor.get("href") or "").strip()
            if not href:
                continue

            full_link = urljoin(page_url, href)
            parsed = urlparse(full_link)
            if parsed.scheme not in {"http", "https"}:
                continue
            if parsed.netloc.lower() != page_domain:
                continue
            if full_link in seen:
                continue

            anchor_text = truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=240)
            snippet = _snippet_from_anchor(anchor)
            if not _is_job_like(anchor_text or snippet, full_link):
                continue

            raw_text = snippet or anchor_text
            if not raw_text:
                continue

            candidates.append(
                JobCandidate(
                    source_link=full_link,
                    source_type=source_type,
                    content_type=ContentType.TEXT,
                    raw_text=raw_text,
                    title_hint=(anchor_text or raw_text)[:120],
                    ministry_hint=getattr(self.source_entry, "name", None),
                )
            )
            seen.add(full_link)

            if len(candidates) >= limit:
                break

        self.logger.info(
            "GenericJobsSpider collected %s candidates | source=%s | url=%s",
            len(candidates),
            self.source_name,
            start_url,
        )
        return candidates
