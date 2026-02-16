from __future__ import annotations

import sys
import time
from pathlib import Path

import psycopg
from psycopg import OperationalError
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings

_SUPABASE_CLIENT: Client | None = None
_SUPABASE_CLIENT_KEY: tuple[str, str] | None = None


def get_supabase_client(
    supabase_url: str | None = None,
    supabase_anon_key: str | None = None,
) -> Client | None:
    """Return a cached Supabase SDK client, or None when config is incomplete."""
    global _SUPABASE_CLIENT
    global _SUPABASE_CLIENT_KEY

    resolved_url = supabase_url or settings.supabase_url
    resolved_key = supabase_anon_key or settings.supabase_anon_key
    if not resolved_url or not resolved_key:
        return None

    client_key = (resolved_url, resolved_key)
    if _SUPABASE_CLIENT is None or _SUPABASE_CLIENT_KEY != client_key:
        _SUPABASE_CLIENT = create_client(resolved_url, resolved_key)
        _SUPABASE_CLIENT_KEY = client_key

    return _SUPABASE_CLIENT


def get_db_connection(db_url: str | None = None) -> psycopg.Connection:
    """Return a PostgreSQL connection with retry and exponential backoff."""
    logger = get_logger("database.supabase_client")
    resolved_db_url = db_url or settings.supabase_db_url
    if not resolved_db_url:
        raise ValueError(
            "SUPABASE_DB_URL is missing. Add it to .env for DB-backed mode "
            "or run in crawl-only mode."
        )

    for attempt in range(settings.http_max_retries + 1):
        try:
            conn = psycopg.connect(resolved_db_url, connect_timeout=10, autocommit=False)
            logger.info("Database connection established")
            return conn
        except OperationalError:
            if attempt >= settings.http_max_retries:
                logger.exception("Unable to connect to database after retries")
                raise

            wait_seconds = 2 ** attempt
            logger.warning(
                "Database connection retry | attempt=%s/%s | wait=%.2fs",
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    raise RuntimeError("Database connection attempts exhausted")


def health_check(db_url: str | None = None) -> tuple[bool, str]:
    """Run a simple SELECT 1 against the database."""
    logger = get_logger("database.supabase_client")
    try:
        with get_db_connection(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return True, "Database health check passed"
    except Exception as exc:
        logger.exception("Database health check failed")
        return False, f"Database health check failed: {exc}"
