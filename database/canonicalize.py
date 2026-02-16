from __future__ import annotations

import hashlib
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from database.supabase_client import get_db_connection

UPSERT_CANONICAL_SQL = """
SELECT public.upsert_canonical_job(
    %(p_fingerprint)s,
    %(p_title)s,
    %(p_ministry)s,
    %(p_city)s,
    %(p_deadline)s
) AS canonical_id;
"""

_WHITESPACE = re.compile(r"\s+")
_UNKNOWN_TITLE_MARKERS = {"unknown", "unknown title", "n/a", "na", "none", "null"}
_SUPABASE_CLIENT: Client | None = None


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    cleaned = _WHITESPACE.sub(" ", str(value).strip().lower())
    return cleaned


def _normalize_title_for_storage(value: Any) -> str | None:
    text = _WHITESPACE.sub(" ", str(value or "").strip())
    if not text:
        return None
    if text.lower() in _UNKNOWN_TITLE_MARKERS:
        return None
    return text


def _coerce_deadline(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _resolve_fingerprint(job_record: Mapping[str, Any]) -> str | None:
    explicit = str(job_record.get("job_fingerprint") or "").strip()
    if explicit:
        return explicit

    title = _normalize_text(_normalize_title_for_storage(job_record.get("title")))
    ministry = _normalize_text(job_record.get("ministry_department"))
    city = _normalize_text(job_record.get("city"))
    if not any((title, ministry, city)):
        return None

    material = "|".join([title, ministry, city])
    return f"soft:{hashlib.sha1(material.encode('utf-8')).hexdigest()}"


def _canonical_params(job_record: Mapping[str, Any], fingerprint: str) -> dict[str, Any]:
    return {
        "p_fingerprint": fingerprint,
        "p_title": _normalize_title_for_storage(job_record.get("title")),
        "p_ministry": str(job_record.get("ministry_department") or "").strip() or None,
        "p_city": str(job_record.get("city") or "").strip() or None,
        "p_deadline": _coerce_deadline(job_record.get("deadline")),
    }


def _get_supabase_client() -> Client | None:
    global _SUPABASE_CLIENT
    if not settings.has_supabase_sdk:
        return None
    if _SUPABASE_CLIENT is None:
        _SUPABASE_CLIENT = create_client(settings.supabase_url, settings.supabase_anon_key)
    return _SUPABASE_CLIENT


def _extract_supabase_scalar(response: Any) -> str | None:
    payload: Any
    if isinstance(response, dict):
        payload = response.get("data")
    else:
        payload = getattr(response, "data", None)

    if isinstance(payload, str):
        text = payload.strip()
        return text or None

    if isinstance(payload, list) and payload:
        first = payload[0]
        if isinstance(first, str):
            text = first.strip()
            return text or None
        if isinstance(first, dict):
            value = first.get("canonical_id")
            if value is None and first:
                value = next(iter(first.values()))
            text = str(value or "").strip()
            return text or None

    if isinstance(payload, dict):
        value = payload.get("canonical_id")
        if value is None and payload:
            value = next(iter(payload.values()))
        text = str(value or "").strip()
        return text or None

    return None


def _upsert_via_postgres(params: dict[str, Any]) -> str | None:
    logger = get_logger("database.canonicalize")
    if not settings.has_postgres_url:
        return None

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(UPSERT_CANONICAL_SQL, params)
                row = cur.fetchone()
            conn.commit()
            if not row or row[0] is None:
                return None
            return str(row[0])
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during canonical upsert")

            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Postgres canonical upsert failed after retries | fingerprint=%s",
                    params.get("p_fingerprint"),
                )
                return None

            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying canonical upsert (postgres) | attempt=%s/%s | sleep=%.2fs",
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
                    logger.exception("Failed to close Postgres connection after canonical upsert")

    return None


def _upsert_via_supabase(params: dict[str, Any]) -> str | None:
    logger = get_logger("database.canonicalize")
    client = _get_supabase_client()
    if client is None:
        return None

    for attempt in range(settings.http_max_retries + 1):
        try:
            response = client.rpc("upsert_canonical_job", params).execute()
            return _extract_supabase_scalar(response)
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Supabase canonical upsert failed after retries | fingerprint=%s",
                    params.get("p_fingerprint"),
                )
                return None

            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            logger.warning(
                "Retrying canonical upsert (supabase) | attempt=%s/%s | sleep=%.2fs",
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    return None


def get_or_create_canonical_id(
    job_record: Mapping[str, Any],
    *,
    cache: dict[str, str | None] | None = None,
    has_postgres_url: bool | None = None,
    has_supabase_sdk: bool | None = None,
) -> str | None:
    """Resolve canonical_id for a job using strong fingerprint with safe soft fallback."""
    fingerprint = _resolve_fingerprint(job_record)
    if not fingerprint:
        return None

    if cache is not None and fingerprint in cache:
        return cache[fingerprint]

    params = _canonical_params(job_record, fingerprint=fingerprint)
    resolved_has_postgres = settings.has_postgres_url if has_postgres_url is None else bool(has_postgres_url)
    resolved_has_supabase = settings.has_supabase_sdk if has_supabase_sdk is None else bool(has_supabase_sdk)

    canonical_id: str | None = None
    if resolved_has_postgres:
        canonical_id = _upsert_via_postgres(params)
    if canonical_id is None and resolved_has_supabase:
        canonical_id = _upsert_via_supabase(params)

    if cache is not None:
        cache[fingerprint] = canonical_id

    return canonical_id

