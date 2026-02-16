from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from core.models import JobRecord, SourceType

MAX_TITLE_CHARS = 120
MAX_RAW_TEXT_CHARS = 16000

CITY_PATTERN = re.compile(
    r"\b(Islamabad|Lahore|Karachi|Peshawar|Quetta|Multan|Rawalpindi|Faisalabad)\b",
    flags=re.IGNORECASE,
)
TITLE_TAG_PATTERN = re.compile(r"<title[^>]*>(.*?)</title>", flags=re.IGNORECASE | re.DOTALL)
DATE_PATTERNS = (
    (re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"), "%Y-%m-%d"),
    (re.compile(r"\b(\d{2}-\d{2}-\d{4})\b"), "%d-%m-%Y"),
    (re.compile(r"\b(\d{2}/\d{2}/\d{4})\b"), "%d/%m/%Y"),
)


def _compact_whitespace(value: str) -> str:
    return " ".join(str(value or "").split()).strip()


def _clean_text_for_db(value: str | None) -> str:
    compacted = _compact_whitespace(value or "")
    if len(compacted) <= MAX_RAW_TEXT_CHARS:
        return compacted
    return compacted[:MAX_RAW_TEXT_CHARS].rstrip()


def _extract_title_from_text(raw_text: str) -> str | None:
    title_match = TITLE_TAG_PATTERN.search(raw_text or "")
    if title_match:
        title = _compact_whitespace(title_match.group(1))
        if title:
            return title[:MAX_TITLE_CHARS]

    for line in str(raw_text or "").splitlines():
        normalized = _compact_whitespace(line)
        if not normalized:
            continue
        if len(normalized) < 8:
            continue
        if normalized.lower().startswith(("http://", "https://")):
            continue
        return normalized[:MAX_TITLE_CHARS]
    return None


def _extract_city(raw_text: str) -> str | None:
    match = CITY_PATTERN.search(raw_text or "")
    if not match:
        return None
    value = match.group(1).strip().lower()
    return value.capitalize() if value != "faisalabad" else "Faisalabad"


def _parse_deadline(raw_text: str) -> str | None:
    text = str(raw_text or "")
    for pattern, fmt in DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        try:
            parsed = datetime.strptime(match.group(1), fmt)
            return parsed.date().isoformat()
        except ValueError:
            continue
    return None


def _resolve_source_type(artifact: dict[str, Any]) -> SourceType:
    source_type_value = str(artifact.get("source_type") or "").strip().lower()
    for option in SourceType:
        if source_type_value == option.value:
            return option

    kind = str(artifact.get("registry_kind") or "").strip().lower()
    category = str(artifact.get("registry_category") or "").strip().lower()
    if kind == "newspaper_ads":
        return SourceType.NEWSPAPER_IMAGE
    if category == "aggregator":
        return SourceType.AGGREGATOR
    return SourceType.OFFICIAL_WEBSITE


def build_minimal_job_from_artifact(artifact: dict[str, Any]) -> JobRecord:
    raw_text = str(artifact.get("raw_text") or "")
    title_hint = _compact_whitespace(str(artifact.get("title_hint") or ""))
    derived_title = title_hint or _extract_title_from_text(raw_text) or "Job Advertisement"
    ministry = _compact_whitespace(str(artifact.get("ministry_hint") or artifact.get("source_name") or ""))
    city = _extract_city(raw_text)
    deadline = _parse_deadline(raw_text)
    source_link = str(artifact.get("source_link") or "").strip()
    source_type = _resolve_source_type(artifact)
    language_hint = str(artifact.get("language_hint") or "").strip().lower()
    language = language_hint or ("ur" if source_type == SourceType.NEWSPAPER_IMAGE else "en")

    return JobRecord(
        title=derived_title[:MAX_TITLE_CHARS],
        ministry_department=ministry or None,
        city=city,
        deadline=deadline,
        source_link=source_link,
        source_type=source_type,
        raw_text=_clean_text_for_db(raw_text),
        language=language,
        content_hash=str(artifact.get("content_hash") or "").strip() or None,
        llm_processed_at=None,
        last_seen_at=datetime.now(timezone.utc).isoformat(),
        extraction_error=True,
        is_minimal=True,
        minimal_reason="collector_only_no_ai",
        raw_source=str(artifact.get("media_url") or artifact.get("source_link") or "").strip() or None,
    )
