from __future__ import annotations

import random
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from processor.text_cleaner import clean_html_to_text, truncate_for_llm

_SECTION_HINTS = (
    "job",
    "jobs",
    "vacancy",
    "vacancies",
    "classified",
    "classifieds",
    "career",
    "careers",
    "recruitment",
    "employment",
    "positions",
)
_NEGATIVE_HINTS = ("tender", "tenders", "procurement", "rfp", "rfq", "quotation", "bid")
_MEDIA_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".pdf")


def _has_job_signal(text: str) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in _SECTION_HINTS) and not any(term in lowered for term in _NEGATIVE_HINTS)


def _has_negative_signal(text: str) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in _NEGATIVE_HINTS)


def _is_media_url(url: str) -> bool:
    lowered = (url or "").lower().split("?", 1)[0]
    return lowered.endswith(_MEDIA_EXTENSIONS)


def _content_type_for_media_url(url: str) -> ContentType:
    lowered = (url or "").lower().split("?", 1)[0]
    if lowered.endswith(".pdf"):
        return ContentType.PDF
    return ContentType.IMAGE


class NewspaperAdsSpider(BaseCrawler):
    source_name = "newspaper_ads"

    def __init__(self, source_entry=None, source=None) -> None:
        super().__init__()
        self.source_entry = source_entry or source
        if self.source_entry is not None and getattr(self.source_entry, "id", None):
            self.source_name = str(self.source_entry.id)

    def crawl(self) -> list[JobCandidate]:
        if self.source_entry is None:
            self.logger.warning("NewspaperAdsSpider started without source entry; returning no candidates")
            return []

        try:
            limit = max(1, int(getattr(self, "max_candidates", 25)))
            start_url = getattr(self.source_entry, "listing_url", None) or getattr(self.source_entry, "base_url", None)
            if not start_url:
                self.logger.warning("NewspaperAdsSpider source has no start URL | source=%s", self.source_name)
                return []

            start_response = self._safe_fetch(start_url)
            if start_response is None:
                return []

            start_html = start_response.text or ""
            edition_url = start_response.url or start_url
            soup = BeautifulSoup(start_html, "lxml")

            candidate_pages: list[str] = [edition_url]
            for anchor in soup.select("a[href]"):
                href = (anchor.get("href") or "").strip()
                if not href:
                    continue
                full_link = urljoin(edition_url, href)
                parsed = urlparse(full_link)
                if parsed.scheme not in {"http", "https"}:
                    continue
                if parsed.netloc.lower() != urlparse(edition_url).netloc.lower():
                    continue

                anchor_text = clean_html_to_text(str(anchor))
                if _has_job_signal(f"{anchor_text} {full_link}") and full_link not in candidate_pages:
                    candidate_pages.append(full_link)
                if len(candidate_pages) >= 5:
                    break

            seen_media: set[str] = set()
            candidates: list[JobCandidate] = []

            for page_url in candidate_pages:
                page_response = start_response if page_url == edition_url else self._safe_fetch(page_url)
                if page_response is None:
                    continue
                page_html = page_response.text or ""
                page_soup = BeautifulSoup(page_html, "lxml")
                page_label = page_response.url or page_url

                for candidate in self._extract_media_candidates(
                    soup=page_soup,
                    page_url=page_label,
                    source_name=getattr(self.source_entry, "name", self.source_name),
                    seen_media=seen_media,
                    remaining=max(0, limit - len(candidates)),
                ):
                    candidates.append(candidate)
                    if len(candidates) >= limit:
                        break

                if len(candidates) >= limit:
                    break

            self.logger.info("NewspaperAdsSpider collected %s candidates | source=%s", len(candidates), self.source_name)
            return candidates
        except Exception:
            self.logger.exception("NewspaperAdsSpider failed | source=%s", self.source_name)
            return []

    def _safe_fetch(self, url: str) -> requests.Response | None:
        domain = urlparse(url).netloc.lower()
        headers = {"User-Agent": self.user_agent}

        for attempt in range(self.max_retries + 1):
            self._sleep_for_politeness(domain)
            try:
                response = self.session.get(
                    url,
                    timeout=self.timeout_seconds,
                    verify=self.verify_ssl,
                    headers=headers,
                    allow_redirects=True,
                )
            except requests.RequestException:
                if attempt >= self.max_retries:
                    self.logger.warning("Newspaper fetch failed after retries | url=%s", url)
                    return None
                backoff = (2**attempt) + random.uniform(0, 0.5)
                time.sleep(backoff)
                continue

            if response.status_code in {401, 403}:
                self.logger.warning("Newspaper page blocked (auth/paywall); skipping | url=%s | status=%s", url, response.status_code)
                return None

            if response.status_code >= 400:
                if attempt >= self.max_retries:
                    self.logger.warning("Newspaper HTTP error; skipping | url=%s | status=%s", url, response.status_code)
                    return None
                backoff = (2**attempt) + random.uniform(0, 0.5)
                time.sleep(backoff)
                continue

            if "login" in (response.url or "").lower():
                self.logger.warning("Newspaper page requires login; skipping | url=%s", url)
                return None
            return response

        return None

    def _extract_media_candidates(
        self,
        soup: BeautifulSoup,
        page_url: str,
        source_name: str,
        seen_media: set[str],
        remaining: int,
    ) -> list[JobCandidate]:
        if remaining <= 0:
            return []

        candidates: list[JobCandidate] = []
        base_domain = urlparse(page_url).netloc.lower()

        for node in soup.select("a[href], img[src]"):
            attr = "href" if node.name == "a" else "src"
            raw = (node.get(attr) or "").strip()
            if not raw:
                continue

            media_url = urljoin(page_url, raw)
            parsed = urlparse(media_url)
            if parsed.scheme not in {"http", "https"}:
                continue
            if parsed.netloc.lower() != base_domain:
                continue
            if not _is_media_url(media_url):
                continue
            if media_url in seen_media:
                continue

            context_parent = node.find_parent(["article", "section", "div", "li", "figure", "tr"])
            context_text = clean_html_to_text(str(context_parent or node))
            if _has_negative_signal(f"{context_text} {media_url}"):
                continue
            if not _has_job_signal(f"{context_text} {media_url}"):
                continue

            media_type = _content_type_for_media_url(media_url)
            provenance = f"newspaper={source_name} | edition_url={page_url} | media_url={media_url}"
            title_hint = truncate_for_llm(context_text, max_chars=120) if context_text else None

            candidates.append(
                JobCandidate(
                    source_link=media_url,
                    source_type=SourceType.NEWSPAPER_IMAGE,
                    content_type=media_type,
                    media_url=media_url,
                    image_urls=[media_url] if media_type == ContentType.IMAGE else None,
                    raw_text=truncate_for_llm(context_text, max_chars=2000) if context_text else None,
                    title_hint=title_hint,
                    ministry_hint=source_name,
                    raw_source=provenance,
                    provenance=provenance,
                )
            )
            seen_media.add(media_url)
            if len(candidates) >= remaining:
                break

        return candidates

