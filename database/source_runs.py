from __future__ import annotations

import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from database.supabase_client import get_db_connection

INSERT_SOURCE_RUN_SQL = """
INSERT INTO public.source_runs (
    source_id,
    run_id,
    started_at,
    finished_at,
    status,
    discovered_links,
    artifacts_inserted,
    artifacts_skipped,
    items_failed,
    error_sample
) VALUES (
    %(source_id)s,
    %(run_id)s,
    %(started_at)s,
    %(finished_at)s,
    %(status)s,
    %(discovered_links)s,
    %(artifacts_inserted)s,
    %(artifacts_skipped)s,
    %(items_failed)s,
    %(error_sample)s
);
"""

SELECT_SOURCE_RUNS_SQL = """
SELECT
    source_id,
    run_id,
    started_at,
    finished_at,
    status,
    discovered_links,
    artifacts_inserted,
    artifacts_skipped,
    items_failed,
    error_sample
FROM public.source_runs
WHERE source_id = %(source_id)s
ORDER BY started_at DESC
LIMIT %(limit)s;
"""

SELECT_RECENT_SOURCE_RUNS_SQL = """
SELECT
    source_id,
    run_id,
    started_at,
    finished_at,
    status,
    discovered_links,
    artifacts_inserted,
    artifacts_skipped,
    items_failed,
    error_sample
FROM public.source_runs
WHERE started_at >= %(threshold)s
ORDER BY started_at DESC
LIMIT %(limit)s;
"""

_SUPABASE_CLIENT: Client | None = None


def _coerce_timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    started_at = _coerce_timestamp(payload.get("started_at")) or datetime.now(timezone.utc)
    finished_at = _coerce_timestamp(payload.get("finished_at"))
    status = str(payload.get("status") or "failed").strip().lower()
    if status not in {"ok", "failed"}:
        status = "failed"

    return {
        "source_id": str(payload.get("source_id") or "").strip(),
        "run_id": str(payload.get("run_id") or "").strip(),
        "started_at": started_at,
        "finished_at": finished_at,
        "status": status,
        "discovered_links": max(0, int(payload.get("discovered_links") or 0)),
        "artifacts_inserted": max(0, int(payload.get("artifacts_inserted") or 0)),
        "artifacts_skipped": max(0, int(payload.get("artifacts_skipped") or 0)),
        "items_failed": max(0, int(payload.get("items_failed") or 0)),
        "error_sample": str(payload.get("error_sample") or "").strip() or None,
    }


def _row_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return {
            "source_id": str(row.get("source_id") or ""),
            "run_id": str(row.get("run_id") or ""),
            "started_at": _to_iso(_coerce_timestamp(row.get("started_at"))),
            "finished_at": _to_iso(_coerce_timestamp(row.get("finished_at"))),
            "status": str(row.get("status") or ""),
            "discovered_links": int(row.get("discovered_links") or 0),
            "artifacts_inserted": int(row.get("artifacts_inserted") or 0),
            "artifacts_skipped": int(row.get("artifacts_skipped") or 0),
            "items_failed": int(row.get("items_failed") or 0),
            "error_sample": row.get("error_sample"),
        }

    started_at = row[2]
    finished_at = row[3]
    return {
        "source_id": str(row[0] or ""),
        "run_id": str(row[1] or ""),
        "started_at": _to_iso(_coerce_timestamp(started_at)),
        "finished_at": _to_iso(_coerce_timestamp(finished_at)),
        "status": str(row[4] or ""),
        "discovered_links": int(row[5] or 0),
        "artifacts_inserted": int(row[6] or 0),
        "artifacts_skipped": int(row[7] or 0),
        "items_failed": int(row[8] or 0),
        "error_sample": row[9],
    }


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


def _get_supabase_client() -> Client | None:
    global _SUPABASE_CLIENT
    if not settings.has_supabase_sdk:
        return None
    if _SUPABASE_CLIENT is None:
        _SUPABASE_CLIENT = create_client(settings.supabase_url, settings.supabase_anon_key)
    return _SUPABASE_CLIENT


def _insert_via_postgres(payload: dict[str, Any]) -> bool:
    logger = get_logger("database.source_runs")
    if not settings.has_postgres_url:
        return False

    for attempt in range(settings.http_max_retries + 1):
        conn = None
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(INSERT_SOURCE_RUN_SQL, payload)
            conn.commit()
            return True
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    logger.exception("Postgres rollback failed during source_runs insert")
            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Postgres source_runs insert failed after retries | source_id=%s | run_id=%s",
                    payload.get("source_id"),
                    payload.get("run_id"),
                )
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            time.sleep(wait_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    logger.exception("Failed to close Postgres connection after source_runs insert")

    return False


def _insert_via_supabase(payload: dict[str, Any]) -> bool:
    logger = get_logger("database.source_runs")
    client = _get_supabase_client()
    if client is None:
        return False

    serialized = dict(payload)
    serialized["started_at"] = _to_iso(payload.get("started_at"))
    serialized["finished_at"] = _to_iso(payload.get("finished_at"))

    for attempt in range(settings.http_max_retries + 1):
        try:
            client.table("source_runs").insert(serialized).execute()
            return True
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception(
                    "Supabase source_runs insert failed after retries | source_id=%s | run_id=%s",
                    payload.get("source_id"),
                    payload.get("run_id"),
                )
                return False
            wait_seconds = (2**attempt) + random.uniform(0, 0.5)
            time.sleep(wait_seconds)

    return False


def store_source_run(payload: dict[str, Any]) -> bool:
    normalized = _normalize_payload(payload)
    if not normalized["source_id"] or not normalized["run_id"]:
        return False

    if _insert_via_postgres(normalized):
        return True
    return _insert_via_supabase(normalized)


def _list_runs_from_postgres(source_id: str, limit: int) -> list[dict[str, Any]]:
    if not settings.has_postgres_url:
        return []

    logger = get_logger("database.source_runs")
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                SELECT_SOURCE_RUNS_SQL,
                {"source_id": source_id, "limit": max(1, min(limit, 200))},
            )
            rows = cur.fetchall()
        conn.commit()
        return [_row_to_dict(row) for row in rows]
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                logger.exception("Postgres rollback failed during source_runs list")
        logger.exception("Failed to list source_runs from postgres | source_id=%s", source_id)
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.exception("Failed to close Postgres connection after source_runs list")


def _list_runs_from_supabase(source_id: str, limit: int) -> list[dict[str, Any]]:
    client = _get_supabase_client()
    if client is None:
        return []

    response = (
        client.table("source_runs")
        .select(
            "source_id,run_id,started_at,finished_at,status,discovered_links,artifacts_inserted,artifacts_skipped,items_failed,error_sample"
        )
        .eq("source_id", source_id)
        .order("started_at", desc=True)
        .limit(max(1, min(limit, 200)))
        .execute()
    )
    return [_row_to_dict(row) for row in _extract_rows(response)]


def list_source_runs(source_id: str, limit: int = 50) -> list[dict[str, Any]]:
    normalized_source_id = str(source_id or "").strip()
    if not normalized_source_id:
        return []

    runs = _list_runs_from_postgres(normalized_source_id, limit)
    if runs:
        return runs
    return _list_runs_from_supabase(normalized_source_id, limit)


def _list_recent_runs_from_postgres(window_hours: int, limit: int) -> list[dict[str, Any]]:
    if not settings.has_postgres_url:
        return []

    threshold = datetime.now(timezone.utc) - timedelta(hours=max(1, int(window_hours)))
    logger = get_logger("database.source_runs")
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(
                SELECT_RECENT_SOURCE_RUNS_SQL,
                {"threshold": threshold, "limit": max(1, min(limit, 5000))},
            )
            rows = cur.fetchall()
        conn.commit()
        return [_row_to_dict(row) for row in rows]
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                logger.exception("Postgres rollback failed during source_runs health list")
        logger.exception("Failed to list recent source_runs from postgres")
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.exception("Failed to close Postgres connection after source_runs health list")


def _list_recent_runs_from_supabase(window_hours: int, limit: int) -> list[dict[str, Any]]:
    client = _get_supabase_client()
    if client is None:
        return []

    threshold = (datetime.now(timezone.utc) - timedelta(hours=max(1, int(window_hours)))).isoformat()
    response = (
        client.table("source_runs")
        .select(
            "source_id,run_id,started_at,finished_at,status,discovered_links,artifacts_inserted,artifacts_skipped,items_failed,error_sample"
        )
        .gte("started_at", threshold)
        .order("started_at", desc=True)
        .limit(max(1, min(limit, 5000)))
        .execute()
    )
    return [_row_to_dict(row) for row in _extract_rows(response)]


def list_source_health(window_hours: int = 24) -> list[dict[str, Any]]:
    rows = _list_recent_runs_from_postgres(window_hours, limit=5000)
    if not rows:
        rows = _list_recent_runs_from_supabase(window_hours, limit=5000)

    summary: dict[str, dict[str, Any]] = {}
    for row in rows:
        source_id = str(row.get("source_id") or "").strip()
        if not source_id:
            continue

        if source_id not in summary:
            summary[source_id] = {
                "source_id": source_id,
                "last_run_id": row.get("run_id"),
                "last_started_at": row.get("started_at"),
                "last_finished_at": row.get("finished_at"),
                "last_status": row.get("status"),
                "last_error_sample": row.get("error_sample"),
                "last_discovered_links": int(row.get("discovered_links") or 0),
                "last_artifacts_inserted": int(row.get("artifacts_inserted") or 0),
                "last_artifacts_skipped": int(row.get("artifacts_skipped") or 0),
                "last_items_failed": int(row.get("items_failed") or 0),
                "runs_last_24h": 0,
                "failed_last_24h": 0,
            }

        summary[source_id]["runs_last_24h"] += 1
        if str(row.get("status") or "").lower() == "failed":
            summary[source_id]["failed_last_24h"] += 1

    return [summary[source_id] for source_id in sorted(summary)]

