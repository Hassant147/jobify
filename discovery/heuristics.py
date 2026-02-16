from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from bs4 import BeautifulSoup

POSITIVE_URL_TERMS = (
    "career",
    "careers",
    "job",
    "jobs",
    "vacancy",
    "vacancies",
    "recruitment",
    "hiring",
    "hr",
    "apply",
)

POSITIVE_TEXT_TERMS = (
    "vacancy",
    "vacancies",
    "position",
    "positions",
    "deadline",
    "apply",
    "bps",
    "advertisement",
    "test",
    "recruitment",
    "eligibility",
)

NEGATIVE_TERMS = (
    "tender",
    "tenders",
    "procurement",
    "bid",
    "bidding",
    "rfp",
    "rfq",
    "quotation",
)

NEWS_TERMS = ("press release", "news", "media center", "newsroom")
LOGIN_TERMS = ("login", "signin", "sign-in", "captcha", "account")

AGGREGATOR_DOMAINS = (
    "rozee.pk",
    "mustakbil.com",
    "brightspyre.com",
    "paperpk.com",
    "jobz.pk",
)

COMPANY_HINTS = (
    "nadra",
    "wapda",
    "ogdcl",
    "pia.com.pk",
    "ptcl",
    "sngpl",
    "ssgc",
    "nespak",
    "nha.gov.pk",
)


@dataclass(frozen=True)
class PageAssessment:
    score: float
    confidence_score: float
    category: str
    kind: str
    is_jobs_candidate: bool
    positive_hits: int
    negative_hits: int
    listing_hits: int


def _contains_any(text: str, terms: tuple[str, ...]) -> int:
    lowered = text.lower()
    return sum(1 for term in terms if term in lowered)


def strip_html_text(html: str, max_chars: int = 8000) -> str:
    soup = BeautifulSoup(html or "", "lxml")
    text = soup.get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", text)[:max_chars]


def is_login_or_captcha_url(url: str) -> bool:
    lowered = (url or "").lower()
    return any(term in lowered for term in LOGIN_TERMS)


def is_tender_like(text: str) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in NEGATIVE_TERMS)


def is_job_like(text: str) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in POSITIVE_URL_TERMS + POSITIVE_TEXT_TERMS)


def classify_category(url: str) -> str:
    domain = (urlparse(url).netloc or "").lower()
    if any(domain.endswith(suffix) for suffix in (".gov.pk", ".gop.pk", ".gob.pk")):
        return "official_gov_domain"
    if any(domain == agg or domain.endswith(f".{agg}") for agg in AGGREGATOR_DOMAINS):
        return "aggregator"
    if any(hint in domain for hint in COMPANY_HINTS):
        return "official_company"
    return "unknown"


def classify_kind(url: str, text: str, positive_hits: int, negative_hits: int) -> str:
    lowered_url = (url or "").lower()
    lowered_text = (text or "").lower()

    if negative_hits > 0:
        return "tenders"
    if lowered_url.endswith(".pdf") and positive_hits > 0:
        return "official_publication_pdf"
    if "psc" in lowered_url and positive_hits > 0:
        return "psc_listings"
    if ("portal" in lowered_url or "portal" in lowered_text) and positive_hits > 0:
        return "jobs_portal"
    if any(term in lowered_url for term in ("career", "careers", "recruitment", "jobs")) and positive_hits > 0:
        return "careers_page"
    if positive_hits > 0:
        return "careers_page"
    return "unknown"


def likely_jobs_listing_page(url: str, html: str) -> int:
    """Return rough count of job-like links to distinguish listing pages from detail pages."""
    _ = url
    soup = BeautifulSoup(html or "", "lxml")
    hits = 0
    for anchor in soup.select("a[href]"):
        anchor_text = anchor.get_text(" ", strip=True)
        href = str(anchor.get("href") or "")
        combined = f"{anchor_text} {href}"
        if is_tender_like(combined):
            continue
        if is_job_like(combined):
            hits += 1
    return hits


def assess_page(url: str, html: str, title: str | None = None) -> PageAssessment:
    text = f"{title or ''} {strip_html_text(html)}"
    url_hits = _contains_any(url, POSITIVE_URL_TERMS)
    text_hits = _contains_any(text, POSITIVE_TEXT_TERMS)
    negative_hits = _contains_any(f"{url} {text}", NEGATIVE_TERMS)
    news_hits = _contains_any(text, NEWS_TERMS)
    listing_hits = likely_jobs_listing_page(url=url, html=html)

    score = (
        (url_hits * 2.0)
        + (text_hits * 1.5)
        + min(4.0, listing_hits * 0.5)
        - (negative_hits * 4.0)
        - (news_hits * 1.0)
    )
    score = max(-10.0, min(20.0, score))
    confidence = max(0.0, min(1.0, (score + 10.0) / 30.0))

    kind = classify_kind(
        url=url,
        text=text,
        positive_hits=(url_hits + text_hits + (1 if listing_hits > 0 else 0)),
        negative_hits=negative_hits,
    )
    category = classify_category(url)
    is_jobs_candidate = confidence >= 0.45 and kind not in {"tenders", "unknown"}

    return PageAssessment(
        score=score,
        confidence_score=confidence,
        category=category,
        kind=kind,
        is_jobs_candidate=is_jobs_candidate,
        positive_hits=(url_hits + text_hits),
        negative_hits=negative_hits,
        listing_hits=listing_hits,
    )
