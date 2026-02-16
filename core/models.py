from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourceType(str, Enum):
    OFFICIAL_WEBSITE = "official_website"
    NEWSPAPER_IMAGE = "newspaper_image"
    AGGREGATOR = "aggregator"


class ContentType(str, Enum):
    TEXT = "text"
    HTML = "html"
    IMAGE = "image"
    PDF = "pdf"


class JobStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    UNKNOWN = "unknown"


class JobCandidate(BaseModel):
    """Raw candidate discovered by a crawler before AI normalization."""

    model_config = ConfigDict(extra="ignore")

    source_link: str
    source_type: SourceType
    content_type: ContentType
    raw_text: str | None = None
    media_url: str | None = None
    image_urls: list[str] | None = None
    ministry_hint: str | None = None
    title_hint: str | None = None
    language_hint: str | None = None
    raw_source: str | None = None
    provenance: str | None = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("source_link")
    @classmethod
    def _validate_source_link(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("source_link must not be empty")
        return normalized

    @field_validator("image_urls")
    @classmethod
    def _normalize_image_urls(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value if item and item.strip()]
        return cleaned or None

    @field_validator("media_url", "raw_source", "provenance")
    @classmethod
    def _normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class JobRecord(BaseModel):
    """Normalized job payload to persist into the jobs table."""

    model_config = ConfigDict(extra="ignore")

    title: str | None = None
    ministry_department: str | None = None
    bps_scale: str | None = None
    city: str | None = None
    deadline: str | None = None
    education_required: str | None = None
    experience_years: int | None = None
    source_link: str
    source_type: SourceType
    raw_text: str | None = None
    language: str = "en"
    embedding: list[float] | None = None
    content_hash: str | None = None
    llm_processed_at: str | None = None
    last_seen_at: str | None = None
    status: JobStatus | None = None
    expired_at: str | None = None
    job_fingerprint: str | None = None
    canonical_id: str | None = None
    extraction_error: bool = False
    is_minimal: bool = False
    minimal_reason: str | None = None
    raw_source: str | None = None

    @field_validator("source_link")
    @classmethod
    def _validate_source_link(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("source_link must not be empty")
        return normalized

    @field_validator("experience_years")
    @classmethod
    def _coerce_experience(cls, value: int | str | None) -> int | None:
        if value in (None, ""):
            return None
        return int(value)

    @classmethod
    def minimal_from_candidate(
        cls,
        candidate: JobCandidate,
        extraction_error: bool = True,
        raw_text: str | None = None,
        raw_source: str | None = None,
    ) -> "JobRecord":
        text_value = raw_text
        if text_value is None:
            text_value = candidate.raw_text or ""

        raw_source_value = raw_source
        if raw_source_value is None:
            if candidate.raw_source:
                raw_source_value = candidate.raw_source
            elif candidate.provenance:
                raw_source_value = candidate.provenance
            elif candidate.content_type == ContentType.IMAGE and candidate.image_urls:
                raw_source_value = "\n".join(candidate.image_urls)
            elif candidate.media_url:
                raw_source_value = candidate.media_url
            else:
                raw_source_value = candidate.raw_text

        language = candidate.language_hint
        if not language:
            language = "ur" if candidate.source_type == SourceType.NEWSPAPER_IMAGE else "en"

        return cls(
            title=candidate.title_hint or "Unknown Title",
            ministry_department=candidate.ministry_hint,
            source_link=candidate.source_link,
            source_type=candidate.source_type,
            raw_text=text_value,
            language=language,
            embedding=None,
            extraction_error=extraction_error,
            raw_source=raw_source_value,
        )
