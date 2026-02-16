from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from database.supabase_client import get_db_connection

UPDATE_EXPIRED_SQL = """
UPDATE public.jobs
SET
    status = 'expired',
    expired_at = COALESCE(expired_at, NOW()),
    updated_at = NOW()
WHERE
    deadline IS NOT NULL
    AND deadline < CURRENT_DATE
    AND status <> 'expired';
"""


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Mark jobs as expired when deadline < current date.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would run without writing updates.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    logger = get_logger("scripts.mark_expired")
    if not settings.has_postgres_url:
        logger.error("SUPABASE_DB_URL is required for mark_expired.py")
        return 1

    if args.dry_run:
        logger.info("Dry-run enabled; no updates executed.")
        print("Would execute SQL:\n" + UPDATE_EXPIRED_SQL.strip())
        return 0

    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(UPDATE_EXPIRED_SQL)
            updated = int(cur.rowcount or 0)
        conn.commit()
        print(f"updated={updated}")
        return 0
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                logger.exception("Rollback failed in mark_expired.py")
        logger.exception("Failed to mark expired jobs")
        return 1
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.exception("Failed to close DB connection in mark_expired.py")


if __name__ == "__main__":
    sys.exit(main())
