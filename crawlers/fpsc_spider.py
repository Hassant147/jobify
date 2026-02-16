from __future__ import annotations

from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from processor.text_cleaner import clean_html_to_text, truncate_for_llm

_FPSC_ALLOWED_HOST = "www.fpsc.gov.pk"
_FPSC_CATEGORY_PREFIX = "/category/"
_FPSC_LINK_BLOCKLIST = (
    "result",
    "final-result",
    "interview",
    "syllabus",
    "tender",
    "procurement",
)
_FPSC_KEYWORDS = (
    "job",
    "jobs",
    "vacancy",
    "vacancies",
    "recruitment",
    "career",
    "careers",
    "advertisement",
    "apply",
    "post",
    "posts",
)


def _canonical_candidate_link(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{path}{query}"


def _listing_text(anchor) -> str:
    for tag_name in ("tr", "li", "article", "section", "div"):
        parent = anchor.find_parent(tag_name)
        if parent is not None:
            return truncate_for_llm(clean_html_to_text(str(parent)), max_chars=1200)
    return truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=1200)


def _looks_like_job_link(text: str, url: str) -> bool:
    combined = f"{text} {url}".lower()
    return any(keyword in combined for keyword in _FPSC_KEYWORDS)


def _is_allowed_fpsc_category_link(url: str) -> bool:
    lowered = url.lower()
    if "online.fpsc.gov.pk" in lowered:
        return False

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.netloc.lower() != _FPSC_ALLOWED_HOST:
        return False
    if not parsed.path.startswith(_FPSC_CATEGORY_PREFIX):
        return False
    if parsed.fragment:
        return False
    if any(keyword in lowered for keyword in _FPSC_LINK_BLOCKLIST):
        return False
    return True


class FPSCSpider(BaseCrawler):
    source_name = "fpsc"
    seed_urls = [
        "https://www.fpsc.gov.pk/category/general-recruitment",
        "https://www.fpsc.gov.pk/category/consolidated-advertisement",
    ]
    ministry_default = "Federal Public Service Commission"

    def crawl(self) -> list[JobCandidate]:
        try:
            limit = max(1, int(getattr(self, "max_candidates", 25)))
            candidates: list[JobCandidate] = []
            seen_links: set[str] = set()
            seed_links = {_canonical_candidate_link(seed_url) for seed_url in self.seed_urls}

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

                    full_link = urljoin(page_url, href).strip()
                    canonical_link = _canonical_candidate_link(full_link)
                    if canonical_link in seen_links or canonical_link in seed_links:
                        continue
                    if not _is_allowed_fpsc_category_link(canonical_link):
                        continue

                    title_text = truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=240)
                    snippet = _listing_text(anchor)
                    if not _looks_like_job_link(title_text or snippet, canonical_link):
                        continue

                    raw_text = snippet or title_text
                    if not raw_text:
                        continue

                    candidates.append(
                        JobCandidate(
                            source_link=canonical_link,
                            source_type=SourceType.OFFICIAL_WEBSITE,
                            content_type=ContentType.TEXT,
                            raw_text=raw_text,
                            title_hint=(title_text or raw_text)[:120],
                            ministry_hint=self.ministry_default,
                        )
                    )
                    seen_links.add(canonical_link)

                    if len(candidates) >= limit:
                        self.logger.info("FPSC spider collected %s candidates", len(candidates))
                        return candidates

            self.logger.info("FPSC spider collected %s candidates", len(candidates))
            return candidates
        except Exception:
            self.logger.exception("FPSC spider failed")
            return []
