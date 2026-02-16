from __future__ import annotations

import hashlib
import random
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from core.fingerprint import compute_job_fingerprint
from core.models import JobRecord, SourceType
from core.status import compute_status
from database.canonicalize import get_or_create_canonical_id
from database.supabase_client import get_db_connection

SCHEMA_KEYS = [
    "title",
    "ministry_department",
    "bps_scale",
    "city",
    "deadline",
    "education_required",
    "experience_years",
    "source_link",
    "source_type",
    "raw_text",
    "language",
    "embedding",
    "llm_processed_at",
    "last_seen_at",
    "status",
    "expired_at",
    "job_fingerprint",
    "canonical_id",
    "extraction_error",
    "is_minimal",
    "minimal_reason",
    "raw_source",
]

UPSERT_SQL = """
INSERT INTO public.jobs (
    title,
    ministry_department,
    bps_scale,
    city,
    deadline,
    education_required,
    experience_years,
    source_link,
    source_type,
    raw_text,
    language,
    embedding,
    content_hash,
    llm_processed_at,
    last_seen_at,
    status,
    expired_at,
    job_fingerprint,
    canonical_id,
    extraction_error,
    is_minimal,
    minimal_reason,
    raw_source
) VALUES (
    %(title)s,
    %(ministry_department)s,
    %(bps_scale)s,
    %(city)s,
    %(deadline)s,
    %(education_required)s,
    %(experience_years)s,
    %(source_link)s,
    %(source_type)s,
    %(raw_text)s,
    %(language)s,
    %(embedding)s,
    %(content_hash)s,
    %(llm_processed_at)s,
    %(last_seen_at)s,
    %(status)s,
    %(expired_at)s,
    %(job_fingerprint)s,
    %(canonical_id)s,
    %(extraction_error)s,
    %(is_minimal)s,
    %(minimal_reason)s,
    %(raw_source)s
)
ON CONFLICT (source_link) DO UPDATE SET
    title = EXCLUDED.title,
    ministry_department = EXCLUDED.ministry_department,
    bps_scale = EXCLUDED.bps_scale,
    city = EXCLUDED.city,
    deadline = EXCLUDED.deadline,
    education_required = EXCLUDED.education_required,
    experience_years = EXCLUDED.experience_years,
    source_type = EXCLUDED.source_type,
    raw_text = EXCLUDED.raw_text,
    language = EXCLUDED.language,
    embedding = EXCLUDED.embedding,
    content_hash = EXCLUDED.content_hash,
    llm_processed_at = COALESCE(EXCLUDED.llm_processed_at, public.jobs.llm_processed_at),
    last_seen_at = COALESCE(EXCLUDED.last_seen_at, public.jobs.last_seen_at),
    status = EXCLUDED.status,
    expired_at = EXCLUDED.expired_at,
    job_fingerprint = EXCLUDED.job_fingerprint,
    canonical_id = EXCLUDED.canonical_id,
    extraction_error = EXCLUDED.extraction_error,
    is_minimal = EXCLUDED.is_minimal,
    minimal_reason = EXCLUDED.minimal_reason,
    raw_source = EXCLUDED.raw_source,
    updated_at = NOW()
RETURNING (xmax = 0) AS inserted;
"""

SELECT_JOB_CACHE_SQL = """
SELECT source_link, content_hash, is_minimal
FROM public.jobs
WHERE source_link = %(source_link)s
LIMIT 1;
"""

TOUCH_JOB_SQL = """
UPDATE public.jobs
SET updated_at = NOW(), last_seen_at = NOW()
WHERE source_link = %(source_link)s;
"""

UPDATE_JOB_FROM_MINIMAL_SQL = """
UPDATE public.jobs
SET
    raw_text = CASE
        WHEN COALESCE(BTRIM((%(raw_text)s)::text), '') = '' THEN public.jobs.raw_text
        ELSE (%(raw_text)s)::text
    END,
    content_hash = COALESCE((%(content_hash)s)::text, public.jobs.content_hash),
    last_seen_at = COALESCE((%(last_seen_at)s)::timestamptz, public.jobs.last_seen_at, NOW()),
    updated_at = NOW()
WHERE source_link = (%(source_link)s)::text
RETURNING source_link;
"""

_SUPABASE_CLIENT: Client | None = None


@dataclass(frozen=True)
class ExistingJobState:
    source_link: str
    content_hash: str | None
    is_minimal: bool | None


def _coerce_deadline(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _coerce_experience(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _coerce_timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    try:
        normalized = str(value).strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _to_iso_or_none(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _embedding_to_vector_literal(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return None

    try:
        serialized = ",".join(str(float(item)) for item in value)
        return f"[{serialized}]"
    except (TypeError, ValueError):
        return None


def _normalize_record(record: JobRecord | dict[str, Any]) -> JobRecord:
    if isinstance(record, JobRecord):
        return record

    prepared = dict(record)
    source_type = prepared.get("source_type")
    allowed = {item.value for item in SourceType}
    if source_type not in allowed:
        prepared["source_type"] = SourceType.AGGREGATOR.value

    return JobRecord.model_validate(prepared)


def normalize_job_payload(payload: JobRecord | dict[str, Any]) -> dict[str, Any]:
    record = _normalize_record(payload)
    normalized = record.model_dump()
    normalized["source_type"] = record.source_type.value
    normalized["title"] = normalized.get("title") or "Unknown Title"
    normalized["source_link"] = (normalized.get("source_link") or "").strip()
    normalized["language"] = normalized.get("language") or "en"
    normalized["raw_text"] = normalized.get("raw_text") or ""
    normalized["extraction_error"] = bool(normalized.get("extraction_error", False))
    normalized["is_minimal"] = bool(normalized.get("is_minimal", False))
    minimal_reason = normalized.get("minimal_reason")
    if minimal_reason is not None:
        minimal_reason = str(minimal_reason).strip() or None
    normalized["minimal_reason"] = minimal_reason

    normalized["deadline"] = _coerce_deadline(normalized.get("deadline"))
    normalized["experience_years"] = _coerce_experience(normalized.get("experience_years"))
    normalized["llm_processed_at"] = _coerce_timestamp(normalized.get("llm_processed_at"))
    normalized["last_seen_at"] = _coerce_timestamp(normalized.get("last_seen_at")) or datetime.now(timezone.utc)

    raw_text = normalized.get("raw_text") or ""
    provided_content_hash = (normalized.get("content_hash") or "").strip()
    normalized["content_hash"] = (
        provided_content_hash
        if provided_content_hash
        else (hashlib.sha256(raw_text.encode("utf-8")).hexdigest() if raw_text else None)
    )
    status, computed_expired_at = compute_status(
        deadline=normalized.get("deadline"),
        now_date=datetime.now(timezone.utc).date(),
    )
    normalized["status"] = status
    normalized["expired_at"] = _coerce_timestamp(normalized.get("expired_at")) or computed_expired_at
    if normalized["status"] != "expired":
        normalized["expired_at"] = None

    normalized["job_fingerprint"] = str(normalized.get("job_fingerprint") or "").strip() or compute_job_fingerprint(
        title=normalized.get("title"),
        ministry_department=normalized.get("ministry_department"),
        deadline=normalized["deadline"].isoformat() if normalized.get("deadline") else None,
        city=normalized.get("city"),
    )
    return normalized


def _supabase_payload(normalized: dict[str, Any]) -> dict[str, Any]:
    payload = {key: normalized.get(key) for key in SCHEMA_KEYS}
    payload["deadline"] = payload["deadline"].isoformat() if payload.get("deadline") else None
    payload["content_hash"] = normalized.get("content_hash")
    payload["llm_processed_at"] = _to_iso_or_none(payload.get("llm_processed_at"))
    payload["last_seen_at"] = _to_iso_or_none(payload.get("last_seen_at"))
    payload["expired_at"] = _to_iso_or_none(payload.get("expired_at"))
    if payload["llm_processed_at"] is None:
        payload.pop("llm_processed_at", None)
    if payload["last_seen_at"] is None:
        payload.pop("last_seen_at", None)
    if payload["expired_at"] is None:
        payload.pop("expired_at", None)
    return payload


def _postgres_payload(normalized: dict[str, Any]) -> dict[str, Any]:
    payload = {key: normalized.get(key) for key in SCHEMA_KEYS}
    payload["embedding"] = _embedding_to_vector_literal(payload.get("embedding"))
    payload["content_hash"] = normalized.get("content_hash")
    payload["llm_processed_at"] = normalized.get("llm_processed_at")
    payload["last_seen_at"] = normalized.get("last_seen_at")
    payload["expired_at"] = normalized.get("expired_at")
    return payload


def _get_supabase_client() -> Client | None:
    global _SUPABASE_CLIENT
    if not settings.has_supabase_sdk:
        return None

    if _SUPABASE_CLIENT is None:
        _SUPABASE_CLIENT = create_client(settings.supabase_url, settings.supabase_anon_key)
    return _SUPABASE_CLIENT


def _extract_supabase_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        data = response.get("data")
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
        return []

    data = getattr(response, "data", None)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _upsert_via_supabase(payload: dict[str, Any]) -> bool:
    logger = get_logger("database.store_job")
    client = _get_supabase_client()
    if client is None:
        return False

    for attempt in range(settings.http_max_retries + 1):
        try:
            client.table("jobs").upsert(payload, on_conflict="source_link").execute()
            return True
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception("Supabase SDK upsert failed after retries | source_link=%s", payload.get("source_link"))
                return False

            wait_seconds = (2 ** attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Supabase SDK upsert | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                payload.get("source_link"),
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return False


def _upsert_via_postgres(payload: dict[str, Any]) -> tuple[bool, bool]:
    logger = get_logger("database.store_job")
    if not settings.has_postgres_url:
        return False, False

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(UPSERT_SQL, payload)
                row = cur.fetchone()
            conn.commit()
            inserted = bool(row[0]) if row else False
            return True, inserted
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed after upsert error")

            if attempt >= settings.http_max_retries:
                logger.exception("Postgres upsert failed after retries | source_link=%s", payload.get("source_link"))
                return False, False

            wait_seconds = (2 ** attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Postgres upsert | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                payload.get("source_link"),
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection")

    return False, False


def _store_job_internal(
    payload: JobRecord | dict[str, Any],
    *,
    canonical_cache: dict[str, str | None] | None = None,
) -> tuple[bool, bool | None, str | None]:
    logger = get_logger("database.store_job")

    try:
        normalized = normalize_job_payload(payload)
    except Exception:
        logger.exception("Payload normalization failed")
        return False, None, None

    if not normalized["source_link"]:
        logger.error("Skipping job because source_link is missing")
        return False, None, None

    try:
        normalized["canonical_id"] = get_or_create_canonical_id(
            normalized,
            cache=canonical_cache,
            has_postgres_url=settings.has_postgres_url,
            has_supabase_sdk=settings.has_supabase_sdk,
        )
    except Exception:
        logger.exception("Canonicalization failed | source_link=%s", normalized["source_link"])
        normalized["canonical_id"] = None

    pg_payload = _postgres_payload(normalized)
    if settings.has_postgres_url:
        pg_ok, inserted = _upsert_via_postgres(pg_payload)
        if pg_ok:
            return True, inserted, "postgres"

    sdk_payload = _supabase_payload(normalized)
    if settings.has_supabase_sdk:
        sdk_ok = _upsert_via_supabase(sdk_payload)
        if sdk_ok:
            return True, None, "supabase_sdk"

    logger.warning("No DB write path available for source_link=%s", normalized["source_link"])
    return False, None, None


def _get_existing_job_state_via_postgres(source_link: str) -> ExistingJobState | None:
    logger = get_logger("database.store_job")
    if not settings.has_postgres_url:
        return None

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(SELECT_JOB_CACHE_SQL, {"source_link": source_link})
                row = cur.fetchone()
            conn.commit()
            if not row:
                return None
            return ExistingJobState(
                source_link=str(row[0]),
                content_hash=str(row[1]) if row[1] is not None else None,
                is_minimal=bool(row[2]) if row[2] is not None else None,
            )
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during cache lookup")
            if attempt >= settings.http_max_retries:
                logger.exception("Postgres cache lookup failed | source_link=%s", source_link)
                return None
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Postgres cache lookup | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                source_link,
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection after cache lookup")

    return None


def _get_existing_job_state_via_supabase(source_link: str) -> ExistingJobState | None:
    logger = get_logger("database.store_job")
    client = _get_supabase_client()
    if client is None:
        return None

    for attempt in range(settings.http_max_retries + 1):
        try:
            result = (
                client.table("jobs")
                .select("source_link,content_hash,is_minimal")
                .eq("source_link", source_link)
                .limit(1)
                .execute()
            )
            rows = _extract_supabase_rows(result)
            if not rows:
                return None
            row = rows[0]
            return ExistingJobState(
                source_link=str(row.get("source_link") or source_link),
                content_hash=str(row["content_hash"]) if row.get("content_hash") is not None else None,
                is_minimal=bool(row["is_minimal"]) if row.get("is_minimal") is not None else None,
            )
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception("Supabase cache lookup failed | source_link=%s", source_link)
                return None
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Supabase cache lookup | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                source_link,
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return None


def get_existing_job_state(source_link: str) -> ExistingJobState | None:
    """Return cached DB state for a source_link when available."""
    normalized_source_link = (source_link or "").strip()
    if not normalized_source_link:
        return None

    state = _get_existing_job_state_via_postgres(normalized_source_link)
    if state is not None:
        return state
    return _get_existing_job_state_via_supabase(normalized_source_link)


def _touch_job_timestamps_via_postgres(source_link: str) -> bool:
    logger = get_logger("database.store_job")
    if not settings.has_postgres_url:
        return False

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(TOUCH_JOB_SQL, {"source_link": source_link})
                updated = int(cur.rowcount or 0)
            conn.commit()
            return updated > 0
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during touch")
            if attempt >= settings.http_max_retries:
                logger.exception("Postgres touch failed | source_link=%s", source_link)
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Postgres touch | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                source_link,
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection after touch")

    return False


def _touch_job_timestamps_via_supabase(source_link: str) -> bool:
    logger = get_logger("database.store_job")
    client = _get_supabase_client()
    if client is None:
        return False

    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {"updated_at": now_iso, "last_seen_at": now_iso}
    for attempt in range(settings.http_max_retries + 1):
        try:
            result = client.table("jobs").update(payload).eq("source_link", source_link).execute()
            rows = _extract_supabase_rows(result)
            if rows:
                return True
            return True
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception("Supabase touch failed | source_link=%s", source_link)
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Supabase touch | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                source_link,
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return False


def touch_job_timestamps(source_link: str) -> bool:
    """Touch updated timestamp for an existing job record."""
    normalized_source_link = (source_link or "").strip()
    if not normalized_source_link:
        return False

    if _touch_job_timestamps_via_postgres(normalized_source_link):
        return True
    return _touch_job_timestamps_via_supabase(normalized_source_link)


def _update_existing_full_job_with_minimal_via_postgres(normalized: dict[str, Any]) -> bool:
    logger = get_logger("database.store_job")
    if not settings.has_postgres_url:
        return False

    payload = {
        "source_link": normalized.get("source_link"),
        "raw_text": normalized.get("raw_text"),
        "content_hash": normalized.get("content_hash"),
        "last_seen_at": normalized.get("last_seen_at"),
    }

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(UPDATE_JOB_FROM_MINIMAL_SQL, payload)
                row = cur.fetchone()
            conn.commit()
            return bool(row)
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during minimal-preserve update")
            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Postgres minimal-preserve update failed | source_link=%s",
                    payload.get("source_link"),
                )
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Postgres minimal-preserve update | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                payload.get("source_link"),
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection after minimal-preserve update")

    return False


def _update_existing_full_job_with_minimal_via_supabase(normalized: dict[str, Any]) -> bool:
    logger = get_logger("database.store_job")
    client = _get_supabase_client()
    if client is None:
        return False

    payload: dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "last_seen_at": _to_iso_or_none(normalized.get("last_seen_at")) or datetime.now(timezone.utc).isoformat(),
    }
    raw_text = normalized.get("raw_text")
    if raw_text:
        payload["raw_text"] = raw_text
    content_hash = normalized.get("content_hash")
    if content_hash:
        payload["content_hash"] = content_hash

    for attempt in range(settings.http_max_retries + 1):
        try:
            client.table("jobs").update(payload).eq("source_link", normalized.get("source_link")).execute()
            return True
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Supabase minimal-preserve update failed | source_link=%s",
                    normalized.get("source_link"),
                )
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying Supabase minimal-preserve update | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                normalized.get("source_link"),
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return False


def _update_existing_full_job_with_minimal(normalized: dict[str, Any]) -> tuple[bool, str | None]:
    if _update_existing_full_job_with_minimal_via_postgres(normalized):
        return True, "postgres"
    if _update_existing_full_job_with_minimal_via_supabase(normalized):
        return True, "supabase_sdk"
    return False, None


def store_job_with_result(payload: JobRecord | dict[str, Any]) -> dict[str, Any]:
    """Store one job and return detailed write metadata."""
    success, inserted, backend = _store_job_internal(payload)
    return {
        "success": bool(success),
        "inserted": inserted,
        "backend": backend,
    }


def store_minimal_job(payload: JobRecord | dict[str, Any]) -> dict[str, Any]:
    """Store a collector-only minimal job record without overwriting full extracted rows."""
    logger = get_logger("database.store_job")
    try:
        base_record = _normalize_record(payload)
        minimal_record = base_record.model_copy(
            update={
                "is_minimal": True,
                "extraction_error": True,
                "llm_processed_at": None,
                "minimal_reason": base_record.minimal_reason or "collector_only_no_ai",
            }
        )
        normalized = normalize_job_payload(minimal_record)
    except Exception:
        logger.exception("Minimal payload normalization failed")
        return {"success": False, "inserted": None, "backend": None, "preserved_full": False}

    existing_state = get_existing_job_state(normalized.get("source_link") or "")
    if existing_state is not None and existing_state.is_minimal is False:
        updated, backend = _update_existing_full_job_with_minimal(normalized)
        return {
            "success": bool(updated),
            "inserted": False if updated else None,
            "backend": backend,
            "preserved_full": True,
        }

    success, inserted, backend = _store_job_internal(minimal_record)
    return {
        "success": bool(success),
        "inserted": inserted,
        "backend": backend,
        "preserved_full": False,
    }


def store_job(payload: JobRecord | dict[str, Any]) -> bool:
    """Store one job via Supabase SDK first, then Postgres fallback."""
    return bool(store_job_with_result(payload)["success"])


def store_jobs(payloads: list[JobRecord | dict[str, Any]]) -> dict[str, int]:
    """Store many jobs with summary counts."""
    summary = {"inserted": 0, "updated": 0, "failed": 0, "sdk_writes": 0, "pg_writes": 0}
    canonical_cache: dict[str, str | None] = {}

    for payload in payloads:
        success, inserted, backend = _store_job_internal(payload, canonical_cache=canonical_cache)
        if not success:
            summary["failed"] += 1
            continue

        if backend == "supabase_sdk":
            summary["sdk_writes"] += 1
            summary["updated"] += 1
            continue

        if backend == "postgres":
            summary["pg_writes"] += 1
            if inserted:
                summary["inserted"] += 1
            else:
                summary["updated"] += 1

    return summary
