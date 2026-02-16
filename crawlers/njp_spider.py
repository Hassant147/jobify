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


class NJPSpider(BaseCrawler):
    source_name = "njp"
    seed_url = "https://njp.gov.pk/"

    def crawl(self) -> list[JobCandidate]:
        try:
            limit = max(1, int(getattr(self, "max_candidates", 25)))
            response = self.fetch(self.seed_url)
            if response is None:
                return []

            soup = BeautifulSoup(response.text, "lxml")
            candidates: list[JobCandidate] = []

            for anchor in soup.select("a[href]"):
                href = (anchor.get("href") or "").strip()
                if not href:
                    continue

                full_link = urljoin(self.seed_url, href)
                if not full_link.startswith("http"):
                    continue

                anchor_text = truncate_for_llm(clean_html_to_text(str(anchor)), max_chars=240)
                listing_text = _listing_text(anchor)
                ministry_hint = _extract_ministry_hint(listing_text)
                title_hint = anchor_text[:120] if anchor_text else None
                if title_hint is None and listing_text:
                    title_hint = listing_text[:120]

                candidates.append(
                    JobCandidate(
                        source_link=full_link,
                        source_type=SourceType.OFFICIAL_WEBSITE,
                        content_type=ContentType.TEXT,
                        raw_text=listing_text,
                        ministry_hint=ministry_hint,
                        title_hint=title_hint,
                    )
                )

                if len(candidates) >= limit:
                    break

            self.logger.info("NJP spider collected %s candidates", len(candidates))
            return candidates
        except Exception:
            self.logger.exception("NJP spider failed")
            return []
