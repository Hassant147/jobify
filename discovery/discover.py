from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import tempfile
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from discovery.heuristics import assess_page, is_job_like, is_login_or_captcha_url, is_tender_like
from discovery.output import write_registry
from discovery.seeds import SeedEntry, get_seed_entries

FAST_DEFAULT_MAX_DOMAINS = 40
FAST_DEFAULT_MAX_PAGES_PER_DOMAIN = 30
DEEP_DEFAULT_MAX_DOMAINS = 200
DEEP_DEFAULT_MAX_PAGES_PER_DOMAIN = 200
FAST_DEFAULT_STOP_AFTER_CANDIDATES = 50
EARLY_STOP_CONFIDENCE_THRESHOLD = 0.85
DEFAULT_PROGRESS_INTERVAL_PAGES = 10
DEFAULT_CACHE_PATH = PROJECT_ROOT / "data" / "discovery_cache.json"
DEFAULT_CACHE_MAX_URLS = 10_000
FAST_JOB_URL_HINTS = (
    "careers",
    "jobs",
    "vacancies",
    "recruitment",
    "hr",
    "hiring",
    "apply",
)


class SearchProvider(Protocol):
    def search(self, query: str, max_results: int = 10) -> list[str]:
        ...


class DisabledSearchProvider:
    def search(self, query: str, max_results: int = 10) -> list[str]:
        _ = (query, max_results)
        return []


@dataclass(frozen=True)
class DiscoveredCandidate:
    id: str
    listing_url: str
    name: str
    base_domain: str
    confidence_score: float
    category: str
    kind: str
    seed_source: str
    notes: str


@dataclass(frozen=True)
class DiscoveryRuntimeOptions:
    mode: str
    max_domains: int
    max_pages_per_domain: int
    follow_job_like_links_only: bool
    stop_after_candidates: int | None


class DiscoveryResumeCache:
    def __init__(self, cache_path: Path, max_urls: int = DEFAULT_CACHE_MAX_URLS) -> None:
        self.cache_path = cache_path
        self.max_urls = max(1, int(max_urls))
        self.last_run_at: str | None = None
        self._seen_urls_by_domain: dict[str, set[str]] = {}
        self._seen_order: deque[tuple[str, str]] = deque()
        self._total_seen = 0

    @classmethod
    def load(
        cls,
        cache_path: Path,
        max_urls: int = DEFAULT_CACHE_MAX_URLS,
        logger=None,
    ) -> "DiscoveryResumeCache":
        cache = cls(cache_path=cache_path, max_urls=max_urls)
        if not cache_path.exists():
            return cache

        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception as exc:
            if logger is not None:
                logger.warning("Failed to load discovery cache; starting empty | path=%s | error=%s", cache_path, exc)
            return cache

        if not isinstance(payload, dict):
            return cache

        cache.last_run_at = str(payload.get("last_run_at") or "").strip() or None

        domain_entries = payload.get("seen_urls_by_domain")
        if isinstance(domain_entries, dict):
            for domain, urls in domain_entries.items():
                normalized_domain = str(domain or "").strip().lower()
                if not normalized_domain or not isinstance(urls, list):
                    continue
                for url in urls:
                    normalized_url = str(url or "").strip()
                    if not normalized_url:
                        continue
                    if cache._add_loaded_item(normalized_domain, normalized_url):
                        continue

        ordered_entries = payload.get("seen_order")
        if isinstance(ordered_entries, list):
            cache._seen_order = deque()
            seen_pairs: set[tuple[str, str]] = set()
            for item in ordered_entries:
                if not isinstance(item, dict):
                    continue
                domain = str(item.get("base_domain") or item.get("domain") or "").strip().lower()
                url = str(item.get("url") or "").strip()
                if not domain or not url:
                    continue
                if url not in cache._seen_urls_by_domain.get(domain, set()):
                    continue
                pair = (domain, url)
                if pair in seen_pairs:
                    continue
                cache._seen_order.append(pair)
                seen_pairs.add(pair)

            # Ensure every loaded URL appears in eviction order.
            for domain, urls in cache._seen_urls_by_domain.items():
                for url in urls:
                    pair = (domain, url)
                    if pair not in seen_pairs:
                        cache._seen_order.append(pair)
                        seen_pairs.add(pair)

        cache._enforce_limit()
        return cache

    def _add_loaded_item(self, base_domain: str, url: str) -> bool:
        seen = self._seen_urls_by_domain.setdefault(base_domain, set())
        if url in seen:
            return False
        seen.add(url)
        self._seen_order.append((base_domain, url))
        self._total_seen += 1
        return True

    def contains(self, base_domain: str, url: str) -> bool:
        normalized_domain = str(base_domain or "").strip().lower()
        normalized_url = str(url or "").strip()
        if not normalized_domain or not normalized_url:
            return False
        return normalized_url in self._seen_urls_by_domain.get(normalized_domain, set())

    def mark_seen(self, base_domain: str, url: str) -> bool:
        normalized_domain = str(base_domain or "").strip().lower()
        normalized_url = str(url or "").strip()
        if not normalized_domain or not normalized_url:
            return False

        seen = self._seen_urls_by_domain.setdefault(normalized_domain, set())
        if normalized_url in seen:
            return False

        seen.add(normalized_url)
        self._seen_order.append((normalized_domain, normalized_url))
        self._total_seen += 1
        self._enforce_limit()
        return True

    def _enforce_limit(self) -> None:
        while self._total_seen > self.max_urls and self._seen_order:
            domain, url = self._seen_order.popleft()
            domain_set = self._seen_urls_by_domain.get(domain)
            if domain_set is None or url not in domain_set:
                continue
            domain_set.remove(url)
            self._total_seen -= 1
            if not domain_set:
                self._seen_urls_by_domain.pop(domain, None)

    def save(self, logger=None) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.last_run_at = datetime.now(timezone.utc).isoformat()
        payload = {
            "last_run_at": self.last_run_at,
            "seen_urls_by_domain": {
                domain: sorted(urls)
                for domain, urls in sorted(self._seen_urls_by_domain.items())
                if urls
            },
            "seen_order": [
                {"base_domain": domain, "url": url}
                for domain, url in self._seen_order
                if url in self._seen_urls_by_domain.get(domain, set())
            ],
        }
        rendered = json.dumps(payload, indent=2, ensure_ascii=True) + "\n"

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self.cache_path.parent),
                prefix=f".{self.cache_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(rendered)
            os.replace(tmp_path, self.cache_path)
        except Exception as exc:
            if logger is not None:
                logger.warning("Failed to save discovery cache | path=%s | error=%s", self.cache_path, exc)


def _candidate_id(listing_url: str, kind: str) -> str:
    parsed = urlparse(listing_url)
    domain = (parsed.netloc or "unknown").replace(".", "-").lower()
    digest = hashlib.sha1(listing_url.encode("utf-8")).hexdigest()[:10]
    return f"disc-{kind}-{domain}-{digest}"[:120]


class _DomainRateLimiter:
    def __init__(self, min_delay_seconds: float = 5.0, jitter_ratio: float = 0.2) -> None:
        self.min_delay_seconds = max(0.0, float(min_delay_seconds))
        self.jitter_ratio = max(0.0, min(1.0, float(jitter_ratio)))
        self._lock = threading.Lock()
        self._last_request_ts: dict[str, float] = {}

    def wait(self, domain: str) -> None:
        if not domain:
            return

        while True:
            with self._lock:
                now = time.monotonic()
                last = self._last_request_ts.get(domain, 0.0)
                multiplier = random.uniform(1.0 - self.jitter_ratio, 1.0 + self.jitter_ratio)
                min_delay = self.min_delay_seconds * multiplier
                wait_for = (last + min_delay) - now
                if wait_for <= 0:
                    self._last_request_ts[domain] = now
                    return
            time.sleep(wait_for)


class _Fetcher:
    def __init__(
        self,
        logger,
        timeout_seconds: float,
        max_retries: int,
        disable_network: bool = False,
    ) -> None:
        self.logger = logger
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.disable_network = disable_network
        self.rate_limiter = _DomainRateLimiter(
            min_delay_seconds=max(5.0, float(settings.crawl_delay_seconds)),
            jitter_ratio=float(settings.crawl_jitter_ratio),
        )
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": settings.user_agent})

    def get(self, url: str, raise_for_status: bool = True) -> requests.Response | None:
        if self.disable_network:
            return None

        domain = urlparse(url).netloc.lower()
        for attempt in range(self.max_retries + 1):
            self.rate_limiter.wait(domain)
            try:
                response = self.session.get(url, timeout=self.timeout_seconds, allow_redirects=True)
                if raise_for_status:
                    response.raise_for_status()
                return response
            except requests.RequestException:
                if attempt >= self.max_retries:
                    self.logger.warning("Discovery fetch failed after retries | url=%s", url)
                    return None
                backoff = (2**attempt) + random.uniform(0, 0.5)
                time.sleep(backoff)

        return None


class _RobotsPolicy:
    def __init__(self, fetcher: _Fetcher) -> None:
        self.fetcher = fetcher
        self._cache: dict[tuple[str, str], RobotFileParser] = {}

    def can_fetch(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        key = (parsed.scheme, parsed.netloc.lower())
        parser = self._cache.get(key)
        if parser is None:
            parser = self._load_parser(parsed.scheme, parsed.netloc.lower())
            self._cache[key] = parser
        try:
            return parser.can_fetch("*", url)
        except Exception:
            return True

    def _load_parser(self, scheme: str, domain: str) -> RobotFileParser:
        parser = RobotFileParser()
        robots_url = f"{scheme}://{domain}/robots.txt"
        response = self.fetcher.get(robots_url, raise_for_status=False)
        if response is not None and response.status_code < 400:
            parser.parse((response.text or "").splitlines())
            return parser
        parser.parse([])
        return parser


class DomainDiscoverer:
    def __init__(
        self,
        seeds: list[SeedEntry],
        max_domains: int,
        max_pages_per_domain: int,
        search_provider: SearchProvider | None = None,
        enable_search: bool = False,
        disable_network: bool = False,
        follow_job_like_links_only: bool = False,
        stop_after_candidates: int | None = None,
        high_confidence_threshold: float = EARLY_STOP_CONFIDENCE_THRESHOLD,
        cache: DiscoveryResumeCache | None = None,
        progress_interval_pages: int = DEFAULT_PROGRESS_INTERVAL_PAGES,
    ) -> None:
        self.logger = get_logger("discovery")
        self.max_domains = max(0, int(max_domains))
        self.max_pages_per_domain = max(1, int(max_pages_per_domain))
        self.search_provider = search_provider or DisabledSearchProvider()
        self.enable_search = enable_search
        self.follow_job_like_links_only = bool(follow_job_like_links_only)
        self.stop_after_candidates = int(stop_after_candidates) if stop_after_candidates else None
        if self.stop_after_candidates is not None and self.stop_after_candidates <= 0:
            self.stop_after_candidates = None
        self.high_confidence_threshold = max(0.0, min(1.0, float(high_confidence_threshold)))
        self.cache = cache
        self.progress_interval_pages = max(1, int(progress_interval_pages))

        self.fetcher = _Fetcher(
            logger=self.logger,
            timeout_seconds=settings.http_timeout_seconds,
            max_retries=settings.http_max_retries,
            disable_network=disable_network,
        )
        self.robots = _RobotsPolicy(fetcher=self.fetcher)
        self.seeds = self._build_seed_set(seeds)

        self._start_ts = time.monotonic()
        self._pages_fetched = 0
        self._domains_processed = 0
        self._candidates_by_kind: Counter[str] = Counter()

    def _build_seed_set(self, base_seeds: list[SeedEntry]) -> list[SeedEntry]:
        seeds = list(base_seeds)
        if not self.enable_search:
            return seeds

        for query in (
            "site:gov.pk jobs",
            "site:gop.pk vacancies",
            '"careers" "gov.pk" Pakistan',
        ):
            try:
                for url in self.search_provider.search(query=query, max_results=20):
                    normalized = self._normalize_url(url)
                    if normalized is None:
                        continue
                    seeds.append(
                        SeedEntry(
                            url=normalized,
                            seed_source=f"search:{query}",
                            seed_type="portal",
                            notes="Search-discovered seed.",
                        )
                    )
            except Exception:
                self.logger.warning("Search provider failed; continuing | query=%s", query)
        return seeds

    def discover(self) -> list[dict[str, object]]:
        candidates: dict[str, DiscoveredCandidate] = {}
        grouped = self._group_by_domain(self.seeds)

        try:
            for domain, domain_seeds in grouped[: self.max_domains]:
                remaining_for_early_stop: int | None = None
                if self.stop_after_candidates is not None:
                    high_conf_now = self._count_high_confidence_candidates(candidates)
                    remaining_for_early_stop = self.stop_after_candidates - high_conf_now
                    if remaining_for_early_stop <= 0:
                        self._print_early_stop(high_conf_now)
                        break

                try:
                    domain_candidates, hit_local_early_stop = self._crawl_domain(
                        domain=domain,
                        seed_urls=domain_seeds,
                        stop_after_high_confidence=remaining_for_early_stop,
                    )
                except Exception:
                    self.logger.exception("Domain crawl failed; continuing | domain=%s", domain)
                    continue

                self._domains_processed += 1

                for candidate in domain_candidates:
                    existing = candidates.get(candidate.listing_url)
                    if existing is None or candidate.confidence_score > existing.confidence_score:
                        candidates[candidate.listing_url] = candidate

                if self.stop_after_candidates is not None:
                    high_conf_total = self._count_high_confidence_candidates(candidates)
                    if high_conf_total >= self.stop_after_candidates:
                        self._print_early_stop(high_conf_total)
                        break
                    if hit_local_early_stop:
                        # Local domain reached requested high-confidence candidate budget.
                        # Re-check global count and stop if threshold has been met.
                        if high_conf_total >= self.stop_after_candidates:
                            self._print_early_stop(high_conf_total)
                            break

            return [
                {
                    "id": candidate.id,
                    "listing_url": candidate.listing_url,
                    "name": candidate.name,
                    "base_domain": candidate.base_domain,
                    "confidence_score": candidate.confidence_score,
                    "category": candidate.category,
                    "kind": candidate.kind,
                    "seed_source": candidate.seed_source,
                    "notes": candidate.notes,
                }
                for candidate in sorted(candidates.values(), key=lambda item: item.confidence_score, reverse=True)
            ]
        finally:
            if self.cache is not None:
                self.cache.save(logger=self.logger)

    def _count_high_confidence_candidates(self, candidates: dict[str, DiscoveredCandidate]) -> int:
        return sum(1 for item in candidates.values() if item.confidence_score >= self.high_confidence_threshold)

    def _print_early_stop(self, high_conf_count: int) -> None:
        print(
            "DISCOVERY_EARLY_STOP "
            f"high_conf_candidates={high_conf_count} "
            f"threshold={self.high_confidence_threshold:.2f} "
            f"stop_after={self.stop_after_candidates}"
        )

    def _group_by_domain(self, seeds: list[SeedEntry]) -> list[tuple[str, list[SeedEntry]]]:
        grouped: dict[str, list[SeedEntry]] = {}
        ordered_domains: list[str] = []
        for seed in seeds:
            normalized = self._normalize_url(seed.url)
            if normalized is None:
                continue
            domain = urlparse(normalized).netloc.lower()
            if domain not in grouped:
                grouped[domain] = []
                ordered_domains.append(domain)
            grouped[domain].append(
                SeedEntry(
                    url=normalized,
                    seed_source=seed.seed_source,
                    seed_type=seed.seed_type,
                    notes=seed.notes,
                    enabled=seed.enabled,
                )
            )
        return [(domain, grouped[domain]) for domain in ordered_domains]

    def _make_candidate(
        self,
        listing_url: str,
        seed: SeedEntry,
        confidence_score: float,
        category: str,
        kind: str,
        title: str | None,
        notes: str,
    ) -> DiscoveredCandidate:
        domain = urlparse(listing_url).netloc.lower()
        name = (title or f"{domain} {kind}".strip())[:180]
        full_notes = notes.strip()
        if seed.notes:
            full_notes = f"{seed.notes} | {full_notes}" if full_notes else seed.notes

        return DiscoveredCandidate(
            id=_candidate_id(listing_url=listing_url, kind=kind),
            listing_url=listing_url,
            name=name,
            base_domain=domain,
            confidence_score=round(float(confidence_score), 3),
            category=category,
            kind=kind,
            seed_source=seed.seed_source,
            notes=full_notes,
        )

    def _crawl_domain(
        self,
        domain: str,
        seed_urls: list[SeedEntry],
        stop_after_high_confidence: int | None = None,
    ) -> tuple[list[DiscoveredCandidate], bool]:
        queue: deque[SeedEntry] = deque(seed_urls)
        queued_urls: set[str] = {item.url for item in seed_urls}
        visited: set[str] = set()
        candidates: dict[str, DiscoveredCandidate] = {}
        high_conf_local_urls: set[str] = set()
        hit_local_early_stop = False

        while queue and len(visited) < self.max_pages_per_domain:
            seed = queue.popleft()
            queued_urls.discard(seed.url)
            current_url = seed.url
            if current_url in visited:
                continue
            if self._is_cached(domain, current_url):
                visited.add(current_url)
                continue
            if is_login_or_captcha_url(current_url):
                self._mark_seen(domain, current_url)
                visited.add(current_url)
                continue

            self._mark_seen(domain, current_url)

            if not self.robots.can_fetch(current_url):
                quick = assess_page(url=current_url, html="", title=None)
                if quick.kind != "tenders" and (quick.positive_hits > 0 or is_job_like(current_url)):
                    blocked_candidate = self._make_candidate(
                        listing_url=current_url,
                        seed=seed,
                        confidence_score=max(0.05, min(0.35, quick.confidence_score)),
                        category=quick.category,
                        kind=quick.kind if quick.kind != "unknown" else "careers_page",
                        title=None,
                        notes="robots blocked",
                    )
                    prior = candidates.get(blocked_candidate.listing_url)
                    if prior is None or blocked_candidate.confidence_score > prior.confidence_score:
                        candidates[blocked_candidate.listing_url] = blocked_candidate
                        if prior is None:
                            self._candidates_by_kind[blocked_candidate.kind] += 1
                        if blocked_candidate.confidence_score >= self.high_confidence_threshold:
                            high_conf_local_urls.add(blocked_candidate.listing_url)
                visited.add(current_url)
                if self._should_stop_local_early(high_conf_local_urls, stop_after_high_confidence):
                    hit_local_early_stop = True
                    break
                continue

            self._pages_fetched += 1
            self._emit_progress_if_needed()
            response = self.fetcher.get(current_url)
            visited.add(current_url)
            if response is None:
                continue

            content_type = (response.headers.get("content-type") or "").lower()
            if "html" not in content_type and "xml" not in content_type:
                continue

            response_url = self._normalize_url(response.url or current_url) or current_url
            response_domain = urlparse(response_url).netloc.lower() or domain
            self._mark_seen(response_domain, response_url)

            html = response.text or ""
            if self._looks_protected_page(html):
                continue

            title = self._extract_title(html)
            assessment = assess_page(url=response_url, html=html, title=title)
            is_listing_candidate = assessment.listing_hits > 0 or assessment.kind in {"jobs_portal", "psc_listings"}
            if assessment.is_jobs_candidate and is_listing_candidate and assessment.kind != "tenders":
                candidate = self._make_candidate(
                    listing_url=response_url,
                    seed=seed,
                    confidence_score=assessment.confidence_score,
                    category=assessment.category,
                    kind=assessment.kind,
                    title=title,
                    notes=f"seed_type={seed.seed_type}",
                )
                prior = candidates.get(candidate.listing_url)
                if prior is None or candidate.confidence_score > prior.confidence_score:
                    candidates[candidate.listing_url] = candidate
                    if prior is None:
                        self._candidates_by_kind[candidate.kind] += 1
                    if candidate.confidence_score >= self.high_confidence_threshold:
                        high_conf_local_urls.add(candidate.listing_url)
                    if self._should_stop_local_early(high_conf_local_urls, stop_after_high_confidence):
                        hit_local_early_stop = True
                        break

            for link in self._extract_links(html=html, current_url=response_url, domain=domain):
                if link in visited or link in queued_urls:
                    continue
                if self._is_cached(domain, link):
                    continue
                if is_tender_like(link):
                    continue
                quick = assess_page(url=link, html="", title=None)
                if quick.kind == "tenders":
                    continue
                queue.append(
                    SeedEntry(
                        url=link,
                        seed_source=seed.seed_source,
                        seed_type=seed.seed_type,
                        notes=seed.notes,
                        enabled=seed.enabled,
                    )
                )
                queued_urls.add(link)

        return list(candidates.values()), hit_local_early_stop

    def _should_stop_local_early(self, high_conf_local_urls: set[str], stop_after_high_confidence: int | None) -> bool:
        if stop_after_high_confidence is None:
            return False
        return len(high_conf_local_urls) >= max(1, int(stop_after_high_confidence))

    def _is_cached(self, base_domain: str, url: str) -> bool:
        if self.cache is None:
            return False
        return self.cache.contains(base_domain=base_domain, url=url)

    def _mark_seen(self, base_domain: str, url: str) -> None:
        if self.cache is None:
            return
        self.cache.mark_seen(base_domain=base_domain, url=url)

    def _emit_progress_if_needed(self) -> None:
        if self._pages_fetched <= 0 or self._pages_fetched % self.progress_interval_pages != 0:
            return

        elapsed = time.monotonic() - self._start_ts
        kind_summary = "none"
        if self._candidates_by_kind:
            kind_summary = ",".join(
                f"{kind}:{count}"
                for kind, count in sorted(self._candidates_by_kind.items())
                if count > 0
            )
        print(
            "DISCOVERY_PROGRESS "
            f"domains_processed={self._domains_processed} "
            f"pages_fetched={self._pages_fetched} "
            f"candidates_by_kind={kind_summary} "
            f"elapsed_seconds={elapsed:.1f}"
        )

    def _normalize_url(self, url: str | None) -> str | None:
        if url is None:
            return None
        cleaned = url.strip()
        if not cleaned:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        normalized, _ = urldefrag(cleaned)
        return normalized

    def _extract_links(self, html: str, current_url: str, domain: str) -> list[str]:
        soup = BeautifulSoup(html or "", "lxml")
        links: list[str] = []
        for anchor in soup.select("a[href]"):
            href = (anchor.get("href") or "").strip()
            if not href:
                continue
            absolute = urljoin(current_url, href)
            normalized = self._normalize_url(absolute)
            if normalized is None:
                continue
            parsed = urlparse(normalized)
            if parsed.netloc.lower() != domain:
                continue
            if is_login_or_captcha_url(normalized):
                continue
            if self.follow_job_like_links_only and not self._is_fast_job_like_url(normalized):
                continue
            links.append(normalized)
        return links

    def _is_fast_job_like_url(self, url: str) -> bool:
        lowered = (url or "").lower()
        return any(term in lowered for term in FAST_JOB_URL_HINTS)

    def _extract_title(self, html: str) -> str:
        soup = BeautifulSoup(html or "", "lxml")
        if soup.title and soup.title.text:
            return " ".join(soup.title.text.split())[:180]
        return ""

    def _looks_protected_page(self, html: str) -> bool:
        lowered = (html or "").lower()
        if "captcha" in lowered:
            return True
        soup = BeautifulSoup(html or "", "lxml")
        if soup.select_one("input[type='password']") is not None:
            return True
        return False


def _resolve_runtime_options(args: argparse.Namespace) -> DiscoveryRuntimeOptions:
    mode = str(args.mode or "fast").strip().lower()
    if mode not in {"fast", "deep"}:
        mode = "fast"

    if mode == "fast":
        max_domains = int(args.max_domains) if args.max_domains is not None else FAST_DEFAULT_MAX_DOMAINS
        max_pages = int(args.max_pages_per_domain) if args.max_pages_per_domain is not None else FAST_DEFAULT_MAX_PAGES_PER_DOMAIN
        stop_after = int(args.stop_after_candidates) if args.stop_after_candidates is not None else FAST_DEFAULT_STOP_AFTER_CANDIDATES
        if stop_after <= 0:
            stop_after = None
        return DiscoveryRuntimeOptions(
            mode=mode,
            max_domains=max(1, max_domains),
            max_pages_per_domain=max(1, max_pages),
            follow_job_like_links_only=True,
            stop_after_candidates=stop_after,
        )

    max_domains = int(args.max_domains) if args.max_domains is not None else DEEP_DEFAULT_MAX_DOMAINS
    max_pages = int(args.max_pages_per_domain) if args.max_pages_per_domain is not None else DEEP_DEFAULT_MAX_PAGES_PER_DOMAIN
    stop_after = int(args.stop_after_candidates) if args.stop_after_candidates is not None else None
    if stop_after is not None and stop_after <= 0:
        stop_after = None
    return DiscoveryRuntimeOptions(
        mode=mode,
        max_domains=max(1, max_domains),
        max_pages_per_domain=max(1, max_pages),
        follow_job_like_links_only=False,
        stop_after_candidates=stop_after,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Discover and merge Pakistan govt-related job sources.")
    parser.add_argument("--mode", choices=("fast", "deep"), default="fast")
    parser.add_argument("--max-domains", type=int, default=None)
    parser.add_argument("--max-pages-per-domain", type=int, default=None)
    parser.add_argument("--confidence-threshold", type=float, default=0.85)
    parser.add_argument("--stop-after-candidates", type=int, default=None)
    parser.add_argument(
        "--out",
        "--registry-path",
        dest="out",
        type=str,
        default=str(PROJECT_ROOT / "sources" / "sources.json"),
        help="Output sources registry path.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Do not write registry; print top candidates only.")
    parser.add_argument("--enable-search", action="store_true", help="Enable search provider expansion.")
    parser.add_argument(
        "--disable-network",
        action="store_true",
        help="Run pipeline without network access (CI/offline safe).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable discovery resume cache.",
    )
    parser.add_argument(
        "--cache-path",
        type=str,
        default=str(DEFAULT_CACHE_PATH),
        help="Path to discovery resume cache JSON.",
    )
    parser.add_argument(
        "--progress-every-pages",
        type=int,
        default=DEFAULT_PROGRESS_INTERVAL_PAGES,
        help="Emit discovery progress every N fetched pages.",
    )
    return parser.parse_args(argv or [])


def main(argv: list[str] | None = None) -> int:
    logger = get_logger("discovery")
    args = _parse_args(argv)
    runtime = _resolve_runtime_options(args)
    seeds = get_seed_entries()

    cache: DiscoveryResumeCache | None = None
    if not bool(args.no_cache):
        cache = DiscoveryResumeCache.load(
            cache_path=Path(args.cache_path),
            max_urls=DEFAULT_CACHE_MAX_URLS,
            logger=logger,
        )

    stop_after_label = runtime.stop_after_candidates if runtime.stop_after_candidates is not None else "none"
    cache_mode = "disabled" if bool(args.no_cache) else "enabled"
    print(
        "DISCOVERY_CONFIG "
        f"mode={runtime.mode} "
        f"max_domains={runtime.max_domains} "
        f"max_pages_per_domain={runtime.max_pages_per_domain} "
        f"follow_job_links_only={str(runtime.follow_job_like_links_only).lower()} "
        f"stop_after_candidates={stop_after_label} "
        f"cache={cache_mode}"
    )

    discoverer = DomainDiscoverer(
        seeds=seeds,
        max_domains=runtime.max_domains,
        max_pages_per_domain=runtime.max_pages_per_domain,
        enable_search=args.enable_search,
        disable_network=args.disable_network,
        follow_job_like_links_only=runtime.follow_job_like_links_only,
        stop_after_candidates=runtime.stop_after_candidates,
        high_confidence_threshold=EARLY_STOP_CONFIDENCE_THRESHOLD,
        cache=cache,
        progress_interval_pages=max(1, int(args.progress_every_pages)),
    )

    try:
        discovered = discoverer.discover()
        if bool(args.dry_run):
            if not discovered:
                print("no candidates discovered")
                return 0
            print(f"DISCOVERY_DRY_RUN total_candidates={len(discovered)}")
            for candidate in discovered[:20]:
                print(
                    f"- score={candidate['confidence_score']:.3f} "
                    f"kind={candidate['kind']} "
                    f"category={candidate['category']} "
                    f"url={candidate['listing_url']}"
                )
            return 0

        summary = write_registry(
            registry_path=Path(args.out),
            discovered_candidates=discovered,
            threshold=float(args.confidence_threshold),
            dry_run=False,
        )
        logger.info("Discovery complete | summary=%s", summary)
        if not discovered:
            print("no candidates discovered")
        return 0
    except Exception:
        logger.exception("Discovery command failed unexpectedly")
        if bool(args.dry_run):
            print("no candidates discovered")
            return 0
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
