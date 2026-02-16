from __future__ import annotations

import random
import sys
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from urllib.parse import urlparse

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from core.models import JobCandidate

_RATE_LIMIT_LOCK = threading.Lock()
_LAST_REQUEST_TS: dict[str, float] = {}


class BaseCrawler(ABC):
    """Base interface and shared HTTP helper for all crawlers."""

    source_name: str = "base"

    def __init__(self) -> None:
        self.logger = get_logger("crawlers").getChild(self.__class__.__name__)
        self.session = requests.Session()

        self.timeout_seconds = settings.http_timeout_seconds
        self.max_retries = settings.http_max_retries
        self.base_delay_seconds = settings.crawl_delay_seconds
        self.jitter_ratio = settings.crawl_jitter_ratio
        self.verify_ssl = True
        self.max_candidates = 25
        self.user_agent = settings.user_agent

        self.session.headers.update({"User-Agent": self.user_agent})

    @abstractmethod
    def crawl(self) -> list[JobCandidate]:
        """Return discovered job candidates for downstream processing."""

    def _sleep_for_politeness(self, domain: str) -> None:
        """Enforce per-domain crawl delay with configurable jitter."""
        if not domain:
            return

        jitter = max(0.0, min(self.jitter_ratio, 1.0))
        multiplier = random.uniform(1.0 - jitter, 1.0 + jitter)
        min_delay = max(0.0, self.base_delay_seconds * multiplier)

        while True:
            with _RATE_LIMIT_LOCK:
                now = time.monotonic()
                last_ts = _LAST_REQUEST_TS.get(domain, 0.0)
                wait_for = (last_ts + min_delay) - now

                if wait_for <= 0:
                    _LAST_REQUEST_TS[domain] = now
                    return

            time.sleep(wait_for)

    def fetch(self, url: str, method: str = "GET", **kwargs) -> requests.Response | None:
        """Fetch URL with timeout, retries, exponential backoff, and politeness controls."""
        domain = urlparse(url).netloc.lower()
        timeout = kwargs.pop("timeout", self.timeout_seconds)
        verify_ssl = kwargs.pop("verify", self.verify_ssl)

        for attempt in range(self.max_retries + 1):
            self._sleep_for_politeness(domain)

            try:
                response = self.session.request(
                    method=method.upper(),
                    url=url,
                    timeout=timeout,
                    verify=verify_ssl,
                    **kwargs,
                )
                response.raise_for_status()
                return response
            except requests.RequestException:
                if attempt >= self.max_retries:
                    self.logger.exception(
                        "HTTP request failed after retries | source=%s | url=%s",
                        self.source_name,
                        url,
                    )
                    return None

                backoff = (2 ** attempt) + random.uniform(0, 0.5)
                self.logger.warning(
                    "Retrying request | source=%s | url=%s | attempt=%s/%s | sleep=%.2fs",
                    self.source_name,
                    url,
                    attempt + 1,
                    self.max_retries,
                    backoff,
                )
                time.sleep(backoff)
