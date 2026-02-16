from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from processor.text_cleaner import clean_html_to_text, truncate_for_llm

_MINISTRY_HINT_RE = re.compile(
    r"((?:Ministry|Department|Directorate|Commission|Authority|Board)\s+of\s+[A-Za-z][A-Za-z\s,&\-/]{2,120})",
    flags=re.IGNORECASE,
)
_JOB_KEYWORDS = (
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


def _listing_text(anchor) -> str:
    for tag_name in ("li", "tr", "article", "section", "div"):
        parent = anchor.find_parent(tag_name)
        if parent is not None:
            return truncate_for_llm(clean_html_to_text(str(parent)), max_chars=1200)
    return truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=1200)


def _extract_ministry_hint(text: str) -> str | None:
    if not text:
        return None
    match = _MINISTRY_HINT_RE.search(text)
    if match is None:
        return None
    return match.group(1).strip(" -,:;")


def _looks_like_job_link(text: str, link: str) -> bool:
    combined = f"{text} {link}".lower()
    return any(keyword in combined for keyword in _JOB_KEYWORDS)


class PPSCSpider(BaseCrawler):
    source_name = "ppsc"
    seed_urls = [
        "https://www.ppsc.gop.pk/",
        "https://www.ppsc.gop.pk/Advertisement.aspx",
    ]
    ministry_default = "Punjab Public Service Commission"

    def crawl(self) -> list[JobCandidate]:
        limit = max(1, int(getattr(self, "max_candidates", 25)))

        try:
            candidates = self._crawl_with_playwright(limit=limit)
            if candidates:
                self.logger.info("PPSC spider collected %s candidates via Playwright", len(candidates))
                return candidates
            self.logger.warning("PPSC Playwright returned no candidates; trying HTTP fallback")
        except Exception:
            self.logger.exception("PPSC Playwright crawl failed; trying HTTP fallback")

        try:
            fallback = self._crawl_with_http(limit=limit)
            self.logger.info("PPSC spider collected %s candidates via HTTP fallback", len(fallback))
            return fallback
        except Exception:
            self.logger.exception("PPSC spider failed")
            return []

    def _crawl_with_playwright(self, limit: int) -> list[JobCandidate]:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright

        timeout_ms = int(max(5.0, min(60.0, float(self.timeout_seconds))) * 1000)
        candidates: list[JobCandidate] = []
        seen_links: set[str] = set()

        with sync_playwright() as playwright:
            browser = None
            context = None
            try:
                browser = playwright.chromium.launch(headless=True)
                context = browser.new_context(
                    user_agent=self.user_agent,
                    ignore_https_errors=not self.verify_ssl,
                )
                page = context.new_page()
                page.set_default_timeout(timeout_ms)

                for seed_url in self.seed_urls:
                    if len(candidates) >= limit:
                        break

                    try:
                        page.goto(seed_url, wait_until="domcontentloaded", timeout=timeout_ms)
                        page.wait_for_timeout(800)
                        html = page.content()
                        page_url = page.url or seed_url
                    except PlaywrightTimeoutError:
                        self.logger.warning("PPSC Playwright timeout | url=%s", seed_url)
                        continue
                    except Exception:
                        self.logger.exception("PPSC Playwright navigation failed | url=%s", seed_url)
                        continue

                    extracted = self._extract_candidates_from_html(
                        html=html,
                        page_url=page_url,
                        seen_links=seen_links,
                        limit=limit - len(candidates),
                    )
                    candidates.extend(extracted)
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        self.logger.warning("PPSC Playwright context close failed")
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        self.logger.warning("PPSC Playwright browser close failed")

        return candidates

    def _crawl_with_http(self, limit: int) -> list[JobCandidate]:
        candidates: list[JobCandidate] = []
        seen_links: set[str] = set()

        for seed_url in self.seed_urls:
            if len(candidates) >= limit:
                break

            response = self.fetch(seed_url)
            if response is None:
                continue

            extracted = self._extract_candidates_from_html(
                html=response.text,
                page_url=response.url or seed_url,
                seen_links=seen_links,
                limit=limit - len(candidates),
            )
            candidates.extend(extracted)

        return candidates

    def _extract_candidates_from_html(
        self,
        html: str,
        page_url: str,
        seen_links: set[str],
        limit: int,
    ) -> list[JobCandidate]:
        if limit <= 0:
            return []

        soup = BeautifulSoup(html, "lxml")
        candidates: list[JobCandidate] = []

        for anchor in soup.select("a[href]"):
            href = (anchor.get("href") or "").strip()
            if not href:
                continue

            full_link = urljoin(page_url, href)
            if not full_link.startswith("http") or full_link in seen_links:
                continue

            anchor_text = truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=240)
            listing_text = _listing_text(anchor)
            if not _looks_like_job_link(anchor_text or listing_text, full_link):
                continue

            raw_text = listing_text or anchor_text
            if not raw_text:
                continue

            ministry_hint = _extract_ministry_hint(listing_text) or self.ministry_default
            title_hint = (anchor_text or raw_text)[:120]

            candidates.append(
                JobCandidate(
                    source_link=full_link,
                    source_type=SourceType.OFFICIAL_WEBSITE,
                    content_type=ContentType.TEXT,
                    raw_text=raw_text,
                    ministry_hint=ministry_hint,
                    title_hint=title_hint,
                )
            )
            seen_links.add(full_link)

            if len(candidates) >= limit:
                break

        return candidates
