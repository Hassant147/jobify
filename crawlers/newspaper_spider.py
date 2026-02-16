from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from crawlers.base import BaseCrawler
from core.models import ContentType, JobCandidate, SourceType
from processor.text_cleaner import clean_html_to_text, truncate_for_llm


def _context_text(node) -> str:
    if node is None:
        return ""
    return truncate_for_llm(clean_html_to_text(str(node)), max_chars=1200)


class NewspaperSpider(BaseCrawler):
    source_name = "newspaper"
    seed_url = "https://epaper.dawn.com/"

    def crawl(self) -> list[JobCandidate]:
        try:
            limit = max(1, int(getattr(self, "max_candidates", 25)))
            response = self.fetch(self.seed_url)
            if response is None:
                return []

            soup = BeautifulSoup(response.text, "lxml")
            candidates: list[JobCandidate] = []
            page_url = response.url or self.seed_url

            for image in soup.select("img[src]"):
                src = (image.get("src") or "").strip()
                if not src:
                    continue

                image_url = urljoin(self.seed_url, src)
                if not image_url.startswith("http"):
                    continue

                parent = image.find_parent(["figure", "article", "li", "div", "a"])
                alt_text = truncate_for_llm(clean_html_to_text(image.get("alt", "")), max_chars=240)
                context_text = _context_text(parent) if parent is not None else ""
                raw_text = alt_text or context_text or None
                title_hint = (alt_text or context_text)[:120] if (alt_text or context_text) else None
                parent_label = parent.name if parent is not None else "img"
                candidates.append(
                    JobCandidate(
                        source_link=image_url,
                        source_type=SourceType.NEWSPAPER_IMAGE,
                        content_type=ContentType.IMAGE,
                        raw_text=raw_text,
                        image_urls=[image_url],
                        title_hint=title_hint,
                        raw_source=f"page={page_url} selector=img[src] parent={parent_label} image={image_url}",
                    )
                )

                if len(candidates) >= min(20, limit):
                    break

            if len(candidates) < limit:
                for anchor in soup.select("a[href]"):
                    href = (anchor.get("href") or "").strip()
                    if not href:
                        continue

                    full_link = urljoin(self.seed_url, href)
                    if not full_link.startswith("http"):
                        continue

                    parent = anchor.find_parent(["article", "li", "div", "section", "a"])
                    snippet = _context_text(parent) if parent is not None else _context_text(anchor)
                    if not snippet:
                        continue

                    candidates.append(
                        JobCandidate(
                            source_link=full_link,
                            source_type=SourceType.NEWSPAPER_IMAGE,
                            content_type=ContentType.TEXT,
                            raw_text=snippet,
                            title_hint=snippet[:120],
                            raw_source=f"page={page_url} selector=a[href] link={full_link}",
                        )
                    )

                    if len(candidates) >= limit:
                        break

            self.logger.info("Newspaper spider collected %s candidates", len(candidates))
            return candidates
        except Exception:
            self.logger.exception("Newspaper spider failed")
            return []
