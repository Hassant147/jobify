from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import SourceType

DEFAULT_REGISTRY_PATH = PROJECT_ROOT / "sources" / "sources.json"


class SourceRegistryError(RuntimeError):
    """Raised when source registry loading or validation fails."""


class PolitenessOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    crawl_delay_seconds: float | None = None
    crawl_jitter_ratio: float | None = None
    http_timeout_seconds: float | None = None
    http_max_retries: int | None = None

    @field_validator("crawl_delay_seconds", "http_timeout_seconds")
    @classmethod
    def _validate_non_negative_float(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value < 0:
            raise ValueError("must be >= 0")
        return value

    @field_validator("http_max_retries")
    @classmethod
    def _validate_non_negative_int(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value < 0:
            raise ValueError("must be >= 0")
        return value

    @field_validator("crawl_jitter_ratio")
    @classmethod
    def _validate_jitter(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value < 0 or value > 1:
            raise ValueError("must be between 0 and 1")
        return value


class SourceRegistryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    base_url: str
    listing_url: str | None = None
    enabled: bool = True
    crawler_module: str | None = None
    source_type: SourceType
    discovered: bool = False
    confidence_score: float | None = None
    category: str | None = None
    kind: str | None = None
    seed_source: str | None = None
    notes: str | None = None
    verify_ssl: bool | None = None
    max_candidates: int | None = None
    requires_playwright: bool = False
    requires_ocr: bool = False
    politeness: PolitenessOverrides | None = None
    priority: Literal["high", "normal"] = "normal"
    profiles: list[str] = Field(default_factory=list)

    @field_validator("id", "name", "base_url")
    @classmethod
    def _validate_non_empty(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("must not be empty")
        return normalized

    @field_validator("crawler_module")
    @classmethod
    def _normalize_crawler_module(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return value

    @field_validator("listing_url")
    @classmethod
    def _validate_listing_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            return None
        if not normalized.startswith(("http://", "https://")):
            raise ValueError("listing_url must start with http:// or https://")
        return normalized

    @field_validator("max_candidates")
    @classmethod
    def _validate_max_candidates(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value <= 0:
            raise ValueError("max_candidates must be a positive integer")
        return value

    @field_validator("confidence_score")
    @classmethod
    def _validate_confidence_score(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if value < 0 or value > 1:
            raise ValueError("confidence_score must be between 0 and 1")
        return value

    @field_validator("category")
    @classmethod
    def _normalize_category(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        aliases = {
            "official_gov_domain": "gov_domain",
            "official_company": "company",
            "newspaper": "aggregator",
        }
        normalized = aliases.get(normalized, normalized)
        allowed = {"gov_domain", "company", "aggregator", "unknown"}
        if normalized not in allowed:
            raise ValueError(f"category must be one of {sorted(allowed)}")
        return normalized

    @field_validator("kind")
    @classmethod
    def _normalize_kind(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        aliases = {"psc_listings": "psc"}
        normalized = aliases.get(normalized, normalized)
        allowed = {
            "jobs_portal",
            "careers_page",
            "psc",
            "unknown",
            "tenders",
            "newspaper_ads",
            "official_publication_pdf",
        }
        if normalized not in allowed:
            raise ValueError(f"kind must be one of {sorted(allowed)}")
        return normalized

    @field_validator("priority")
    @classmethod
    def _normalize_priority(cls, value: str) -> str:
        normalized = str(value or "").strip().lower() or "normal"
        if normalized not in {"high", "normal"}:
            raise ValueError("priority must be either high or normal")
        return normalized

    @field_validator("profiles")
    @classmethod
    def _normalize_profiles(cls, value: list[str] | None) -> list[str]:
        if value is None:
            return []
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            normalized = str(item or "").strip().lower()
            if not normalized:
                continue
            if normalized in seen:
                continue
            cleaned.append(normalized)
            seen.add(normalized)
        return cleaned

    @model_validator(mode="after")
    def _default_crawler_module_for_discovered(self) -> "SourceRegistryEntry":
        if self.crawler_module:
            return self

        if self.discovered and (self.kind or "") in {"careers_page", "jobs_portal", "psc"}:
            self.crawler_module = "crawlers.generic_jobs_spider"
            return self

        raise ValueError("crawler_module is required unless discovered careers/jobs/psc source can use generic crawler")


class SourceRegistryDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[SourceRegistryEntry]


def _coerce_document(raw: object) -> SourceRegistryDocument:
    if isinstance(raw, list):
        return SourceRegistryDocument(sources=raw)
    if isinstance(raw, dict):
        return SourceRegistryDocument.model_validate(raw)
    raise SourceRegistryError("Invalid source registry JSON: expected object or array")


def load_source_registry(path: str | Path | None = None) -> list[SourceRegistryEntry]:
    """Load and validate sources registry from JSON."""
    registry_path = Path(path) if path is not None else DEFAULT_REGISTRY_PATH

    if not registry_path.exists():
        raise SourceRegistryError(f"Source registry not found: {registry_path}")

    try:
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SourceRegistryError(f"Invalid source registry JSON in {registry_path}: {exc}") from exc
    except OSError as exc:
        raise SourceRegistryError(f"Failed to read source registry {registry_path}: {exc}") from exc

    try:
        document = _coerce_document(raw)
    except ValidationError as exc:
        raise SourceRegistryError(f"Invalid source registry schema in {registry_path}: {exc}") from exc

    seen_ids: set[str] = set()
    for source in document.sources:
        if source.id in seen_ids:
            raise SourceRegistryError(f"Duplicate source id in registry: {source.id}")
        seen_ids.add(source.id)

    return document.sources


def get_enabled_sources(entries: list[SourceRegistryEntry]) -> list[SourceRegistryEntry]:
    """Return only sources enabled for crawling."""
    return [entry for entry in entries if entry.enabled]


def select_sources_for_profile(
    entries: list[SourceRegistryEntry],
    profile: str,
) -> tuple[list[SourceRegistryEntry], dict[str, object]]:
    """Select registry entries by ingestion profile rules."""
    normalized_profile = str(profile or "daily_full").strip().lower() or "daily_full"

    if normalized_profile == "daily_full":
        selected = [entry for entry in entries if entry.enabled]
        return selected, {
            "profile": normalized_profile,
            "rule": "enabled_only",
            "matched_profiles": 0,
            "matched_priority": 0,
        }

    if normalized_profile == "hourly_fast":
        selected: list[SourceRegistryEntry] = []
        matched_profiles = 0
        matched_priority = 0
        for entry in entries:
            if not entry.enabled:
                continue
            in_profile = "hourly_fast" in entry.profiles
            is_high = entry.priority == "high"
            if in_profile or is_high:
                selected.append(entry)
                if in_profile:
                    matched_profiles += 1
                if is_high:
                    matched_priority += 1
        return selected, {
            "profile": normalized_profile,
            "rule": "enabled_and(hourly_fast_profile_or_priority_high)",
            "matched_profiles": matched_profiles,
            "matched_priority": matched_priority,
        }

    # admin_manual and any fallback profile select all enabled sources.
    selected = [entry for entry in entries if entry.enabled]
    return selected, {
        "profile": normalized_profile,
        "rule": "enabled_only",
        "matched_profiles": 0,
        "matched_priority": 0,
    }
