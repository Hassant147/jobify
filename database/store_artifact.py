from __future__ import annotations

import hashlib
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from database.supabase_client import get_db_connection

ARTIFACT_CONTENT_TYPES = {"text", "html", "pdf", "image"}

INSERT_ARTIFACT_SQL = """
INSERT INTO public.artifacts (
    source_link,
    source_id,
    base_domain,
    content_type,
    fetched_at,
    content_hash,
    raw_text,
    media_url,
    storage_path,
    http_status,
    fetch_error
) VALUES (
    %(source_link)s,
    %(source_id)s,
    %(base_domain)s,
    %(content_type)s,
    %(fetched_at)s,
    %(content_hash)s,
    %(raw_text)s,
    %(media_url)s,
    %(storage_path)s,
    %(http_status)s,
    %(fetch_error)s
)
RETURNING id;
"""

SELECT_ARTIFACT_BY_HASH_SQL = """
SELECT id, raw_text, media_url, storage_path, http_status, fetch_error
FROM public.artifacts
WHERE source_link = %(source_link)s AND content_hash = %(content_hash)s
LIMIT 1;
"""

UPDATE_ARTIFACT_SQL = """
UPDATE public.artifacts
SET
    fetched_at = %(fetched_at)s,
    raw_text = %(raw_text)s,
    media_url = %(media_url)s,
    storage_path = %(storage_path)s,
    http_status = %(http_status)s,
    fetch_error = %(fetch_error)s
WHERE id = %(id)s;
"""

SELECT_PENDING_EXTRACTION_SQL = """
SELECT
    id,
    source_link,
    source_id,
    base_domain,
    content_type,
    fetched_at,
    content_hash,
    raw_text,
    media_url,
    storage_path,
    http_status,
    fetch_error,
    extracted,
    extracted_at,
    extraction_error,
    extraction_error_reason,
    llm_model
FROM public.artifacts
WHERE
    extracted = FALSE
    AND fetch_error IS NULL
    AND (raw_text IS NOT NULL OR media_url IS NOT NULL)
ORDER BY fetched_at ASC
LIMIT %(limit)s;
"""

UPDATE_EXTRACTION_STATE_SQL = """
UPDATE public.artifacts
SET
    extracted = %(extracted)s,
    extracted_at = %(extracted_at)s,
    extraction_error = %(extraction_error)s,
    extraction_error_reason = %(extraction_error_reason)s,
    llm_model = %(llm_model)s
WHERE id = %(id)s;
"""

_SUPABASE_CLIENT: Client | None = None


def compute_content_hash_from_text(value: str | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def compute_content_hash_from_bytes(value: bytes | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value).hexdigest()


def compute_artifact_hash(*, raw_text: str | None = None, raw_bytes: bytes | None = None) -> str:
    hash_from_text = compute_content_hash_from_text(raw_text)
    if hash_from_text:
        return hash_from_text

    hash_from_bytes = compute_content_hash_from_bytes(raw_bytes)
    if hash_from_bytes:
        return hash_from_bytes

    return hashlib.sha256(b"").hexdigest()


def infer_base_domain(source_link: str) -> str:
    parsed = urlparse(source_link.strip())
    domain = (parsed.netloc or "").strip().lower()
    return domain or "unknown"


def _coerce_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if value in (None, ""):
        return datetime.now(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _normalize_payload(artifact_payload: dict[str, Any]) -> dict[str, Any]:
    source_link = str(artifact_payload.get("source_link") or "").strip()
    source_id = str(artifact_payload.get("source_id") or "").strip()
    content_type = str(artifact_payload.get("content_type") or "").strip().lower()
    if content_type not in ARTIFACT_CONTENT_TYPES:
        raise ValueError(f"Unsupported content_type={content_type!r}")
    if not source_link:
        raise ValueError("source_link is required")
    if not source_id:
        raise ValueError("source_id is required")

    raw_text = artifact_payload.get("raw_text")
    if raw_text is not None:
        raw_text = str(raw_text)
    media_url = artifact_payload.get("media_url")
    if media_url is not None:
        media_url = str(media_url).strip() or None
    storage_path = artifact_payload.get("storage_path")
    if storage_path is not None:
        storage_path = str(storage_path).strip() or None

    content_hash = str(artifact_payload.get("content_hash") or "").strip() or compute_artifact_hash(raw_text=raw_text)
    base_domain = str(artifact_payload.get("base_domain") or "").strip().lower() or infer_base_domain(source_link)

    http_status_value = artifact_payload.get("http_status")
    try:
        http_status = int(http_status_value) if http_status_value is not None else None
    except (TypeError, ValueError):
        http_status = None

    fetch_error = artifact_payload.get("fetch_error")
    if fetch_error is not None:
        fetch_error = str(fetch_error).strip() or None

    return {
        "source_link": source_link,
        "source_id": source_id,
        "base_domain": base_domain,
        "content_type": content_type,
        "fetched_at": _coerce_timestamp(artifact_payload.get("fetched_at")),
        "content_hash": content_hash,
        "raw_text": raw_text,
        "media_url": media_url,
        "storage_path": storage_path,
        "http_status": http_status,
        "fetch_error": fetch_error,
    }


def _get_supabase_client() -> Client | None:
    global _SUPABASE_CLIENT
    if not settings.has_supabase_sdk:
        return None
    if _SUPABASE_CLIENT is None:
        _SUPABASE_CLIENT = create_client(settings.supabase_url, settings.supabase_anon_key)
    return _SUPABASE_CLIENT


def _extract_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        data = response.get("data")
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
        return []

    data = getattr(response, "data", None)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _artifact_needs_update(existing: dict[str, Any], payload: dict[str, Any]) -> bool:
    for key in ("raw_text", "media_url", "storage_path", "http_status", "fetch_error"):
        if payload.get(key) != existing.get(key):
            return True
    return False


def _store_artifact_via_postgres(payload: dict[str, Any]) -> str | None:
    logger = get_logger("database.store_artifact")
    if not settings.has_postgres_url:
        return None

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(SELECT_ARTIFACT_BY_HASH_SQL, payload)
                row = cur.fetchone()
                if row:
                    existing = {
                        "id": str(row[0]),
                        "raw_text": row[1],
                        "media_url": row[2],
                        "storage_path": row[3],
                        "http_status": row[4],
                        "fetch_error": row[5],
                    }
                    if _artifact_needs_update(existing, payload):
                        update_payload = dict(payload)
                        update_payload["id"] = existing["id"]
                        cur.execute(UPDATE_ARTIFACT_SQL, update_payload)
                        conn.commit()
                        return "updated"
                    conn.commit()
                    return "skipped"

                cur.execute(INSERT_ARTIFACT_SQL, payload)
                _ = cur.fetchone()
            conn.commit()
            return "inserted"
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during artifact store")

            if attempt >= settings.http_max_retries:
                logger.exception("Postgres artifact store failed after retries | source_link=%s", payload["source_link"])
                return None

            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying artifact store (postgres) | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                payload["source_link"],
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
                    logger.exception("Failed to close Postgres connection (artifact store)")

    return None


def _store_artifact_via_supabase(payload: dict[str, Any]) -> str | None:
    logger = get_logger("database.store_artifact")
    client = _get_supabase_client()
    if client is None:
        return None

    serialized_payload = dict(payload)
    serialized_payload["fetched_at"] = payload["fetched_at"].isoformat()

    for attempt in range(settings.http_max_retries + 1):
        try:
            result = (
                client.table("artifacts")
                .select("id,raw_text,media_url,storage_path,http_status,fetch_error")
                .eq("source_link", payload["source_link"])
                .eq("content_hash", payload["content_hash"])
                .limit(1)
                .execute()
            )
            rows = _extract_rows(result)
            if rows:
                existing = rows[0]
                if _artifact_needs_update(existing, serialized_payload):
                    (
                        client.table("artifacts")
                        .update(
                            {
                                "fetched_at": serialized_payload["fetched_at"],
                                "raw_text": serialized_payload.get("raw_text"),
                                "media_url": serialized_payload.get("media_url"),
                                "storage_path": serialized_payload.get("storage_path"),
                                "http_status": serialized_payload.get("http_status"),
                                "fetch_error": serialized_payload.get("fetch_error"),
                            }
                        )
                        .eq("id", existing["id"])
                        .execute()
                    )
                    return "updated"
                return "skipped"

            client.table("artifacts").insert(serialized_payload).execute()
            return "inserted"
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception("Supabase artifact store failed after retries | source_link=%s", payload["source_link"])
                return None
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying artifact store (supabase) | source_link=%s | attempt=%s/%s | sleep=%.2fs",
                payload["source_link"],
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return None


def store_artifact(artifact_payload: dict[str, Any]) -> str | None:
    """
    Persist one artifact and return inserted|updated|skipped.
    Returns None when persistence fails on all configured DB paths.
    """
    logger = get_logger("database.store_artifact")
    try:
        payload = _normalize_payload(artifact_payload)
    except Exception:
        logger.exception("Artifact payload normalization failed")
        return None
    status = _store_artifact_via_postgres(payload)
    if status is not None:
        return status
    return _store_artifact_via_supabase(payload)


def list_unextracted_artifacts(limit: int = 50) -> list[dict[str, Any]]:
    batch_limit = max(1, min(int(limit), 1000))
    logger = get_logger("database.store_artifact")

    if settings.has_postgres_url:
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(SELECT_PENDING_EXTRACTION_SQL, {"limit": batch_limit})
                rows = cur.fetchall()
            conn.commit()
            return [
                {
                    "id": str(row[0]),
                    "source_link": row[1],
                    "source_id": row[2],
                    "base_domain": row[3],
                    "content_type": row[4],
                    "fetched_at": row[5],
                    "content_hash": row[6],
                    "raw_text": row[7],
                    "media_url": row[8],
                    "storage_path": row[9],
                    "http_status": row[10],
                    "fetch_error": row[11],
                    "extracted": bool(row[12]),
                    "extracted_at": row[13],
                    "extraction_error": bool(row[14]),
                    "extraction_error_reason": row[15],
                    "llm_model": row[16],
                }
                for row in rows
            ]
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during artifact listing")
            message = str(sys.exc_info()[1] or "")
            if 'relation "public.artifacts" does not exist' in message:
                logger.warning("Artifacts table is missing; run migrations before extraction worker.")
            else:
                logger.exception("Failed to list unextracted artifacts (postgres)")
            return []
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection (artifact listing)")

    client = _get_supabase_client()
    if client is None:
        return []

    try:
        result = (
            client.table("artifacts")
            .select("*")
            .eq("extracted", False)
            .is_("fetch_error", "null")
            .or_("raw_text.not.is.null,media_url.not.is.null")
            .order("fetched_at", desc=False)
            .limit(batch_limit)
            .execute()
        )
        return _extract_rows(result)
    except Exception:
        logger.exception("Failed to list unextracted artifacts (supabase)")
        return []


def update_artifact_extraction_state(
    artifact_id: str,
    *,
    extracted: bool,
    extraction_error: bool,
    extraction_error_reason: str | None = None,
    llm_model: str | None = None,
) -> bool:
    logger = get_logger("database.store_artifact")
    normalized_id = str(artifact_id or "").strip()
    if not normalized_id:
        return False

    payload = {
        "id": normalized_id,
        "extracted": bool(extracted),
        "extracted_at": datetime.now(timezone.utc) if extracted else None,
        "extraction_error": bool(extraction_error),
        "extraction_error_reason": (extraction_error_reason or "").strip() or None,
        "llm_model": (llm_model or "").strip() or None,
    }

    if settings.has_postgres_url:
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(UPDATE_EXTRACTION_STATE_SQL, payload)
                rowcount = int(cur.rowcount or 0)
            conn.commit()
            return rowcount > 0
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during artifact extraction update")
            logger.exception("Failed to update artifact extraction state (postgres) | artifact_id=%s", normalized_id)
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection (artifact extraction update)")

    client = _get_supabase_client()
    if client is None:
        return False

    serialized_payload = {
        "extracted": payload["extracted"],
        "extracted_at": payload["extracted_at"].isoformat() if payload["extracted_at"] else None,
        "extraction_error": payload["extraction_error"],
        "extraction_error_reason": payload["extraction_error_reason"],
        "llm_model": payload["llm_model"],
    }
    try:
        client.table("artifacts").update(serialized_payload).eq("id", normalized_id).execute()
        return True
    except Exception:
        logger.exception("Failed to update artifact extraction state (supabase) | artifact_id=%s", normalized_id)
        return False
