from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from database.supabase_client import get_db_connection, get_supabase_client
from runner.persistent_queue import QUEUE_DB_PATH

MATCH_ARTIFACT_COUNTS_SQL = """
SELECT content_type, COUNT(*)::BIGINT
FROM public.artifacts
WHERE
    fetched_at < %(threshold)s
    AND (extracted = TRUE OR fetch_error IS NOT NULL)
GROUP BY content_type
ORDER BY content_type;
"""

DELETE_ARTIFACTS_SQL = """
DELETE FROM public.artifacts
WHERE
    fetched_at < %(threshold)s
    AND (extracted = TRUE OR fetch_error IS NOT NULL);
"""


@dataclass(frozen=True)
class ArtifactRetentionSummary:
    matched_by_content_type: dict[str, int]
    matched_total: int
    deleted_total: int


def _resolve_threshold(days: int) -> datetime:
    normalized_days = max(1, int(days))
    return datetime.now(timezone.utc) - timedelta(days=normalized_days)


def _cleanup_artifacts_postgres(days: int, dry_run: bool) -> ArtifactRetentionSummary:
    logger = get_logger("scripts.retention_cleanup")
    threshold = _resolve_threshold(days)

    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute(MATCH_ARTIFACT_COUNTS_SQL, {"threshold": threshold})
            rows = cur.fetchall()

            counts: dict[str, int] = {}
            for row in rows:
                content_type = str(row[0] or "unknown")
                counts[content_type] = int(row[1] or 0)

            matched_total = sum(counts.values())
            deleted_total = 0
            if not dry_run and matched_total > 0:
                cur.execute(DELETE_ARTIFACTS_SQL, {"threshold": threshold})
                deleted_total = int(cur.rowcount or 0)

        conn.commit()
        return ArtifactRetentionSummary(
            matched_by_content_type=counts,
            matched_total=matched_total,
            deleted_total=deleted_total,
        )
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                logger.exception("Postgres rollback failed during retention cleanup")
        logger.exception("Artifact retention cleanup failed (postgres)")
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                logger.exception("Failed to close Postgres connection during retention cleanup")


def _cleanup_artifacts_supabase(days: int, dry_run: bool) -> ArtifactRetentionSummary:
    client = get_supabase_client()
    if client is None:
        return ArtifactRetentionSummary(matched_by_content_type={}, matched_total=0, deleted_total=0)

    threshold_iso = _resolve_threshold(days).isoformat()
    response = (
        client.table("artifacts")
        .select("id,content_type")
        .lt("fetched_at", threshold_iso)
        .or_("extracted.eq.true,fetch_error.not.is.null")
        .limit(10000)
        .execute()
    )
    rows = response.get("data", []) if isinstance(response, dict) else getattr(response, "data", []) or []

    counts: dict[str, int] = {}
    artifact_ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        content_type = str(row.get("content_type") or "unknown")
        counts[content_type] = counts.get(content_type, 0) + 1
        artifact_id = str(row.get("id") or "").strip()
        if artifact_id:
            artifact_ids.append(artifact_id)

    deleted_total = 0
    if not dry_run and artifact_ids:
        for idx in range(0, len(artifact_ids), 500):
            chunk = artifact_ids[idx : idx + 500]
            client.table("artifacts").delete().in_("id", chunk).execute()
            deleted_total += len(chunk)

    return ArtifactRetentionSummary(
        matched_by_content_type=counts,
        matched_total=len(artifact_ids),
        deleted_total=deleted_total,
    )


def cleanup_artifacts(days: int = 30, dry_run: bool = False) -> ArtifactRetentionSummary:
    if settings.has_postgres_url:
        return _cleanup_artifacts_postgres(days=days, dry_run=dry_run)
    if settings.has_supabase_sdk:
        return _cleanup_artifacts_supabase(days=days, dry_run=dry_run)
    return ArtifactRetentionSummary(matched_by_content_type={}, matched_total=0, deleted_total=0)


def cleanup_queue_terminal_rows(
    days: int = 30,
    dry_run: bool = False,
    db_path: Path | None = None,
) -> int:
    resolved_db_path = db_path or QUEUE_DB_PATH
    if not resolved_db_path.exists():
        return 0

    threshold_iso = _resolve_threshold(days).isoformat()
    conn = sqlite3.connect(resolved_db_path)
    try:
        table_row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='queue_items'"
        ).fetchone()
        if table_row is None:
            return 0

        cursor = conn.execute(
            """
            SELECT COUNT(*)
            FROM queue_items
            WHERE status IN ('done', 'skipped', 'dead') AND last_seen < ?
            """,
            (threshold_iso,),
        )
        count_row = cursor.fetchone()
        matched_count = int(count_row[0] or 0) if count_row else 0
        if dry_run or matched_count == 0:
            return matched_count

        delete_cursor = conn.execute(
            """
            DELETE FROM queue_items
            WHERE status IN ('done', 'skipped', 'dead') AND last_seen < ?
            """,
            (threshold_iso,),
        )
        conn.commit()
        return int(delete_cursor.rowcount or 0)
    finally:
        conn.close()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Retention cleanup for old extraction artifacts.")
    parser.add_argument("--days", type=int, default=30, help="Delete artifacts older than this many days (default: 30).")
    parser.add_argument("--dry-run", action="store_true", help="Show matched rows without deleting.")
    parser.add_argument(
        "--purge-queue",
        action="store_true",
        help="Also purge terminal queue rows (done/skipped/dead) older than --days.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    if args.days <= 0:
        print("--days must be greater than 0.", file=sys.stderr)
        return 2

    summary = cleanup_artifacts(days=args.days, dry_run=bool(args.dry_run))
    print(
        "Artifacts retention summary | days=%s | dry_run=%s | matched=%s | deleted=%s"
        % (args.days, bool(args.dry_run), summary.matched_total, summary.deleted_total)
    )
    if summary.matched_by_content_type:
        for content_type in sorted(summary.matched_by_content_type):
            print("  - %s: %s" % (content_type, summary.matched_by_content_type[content_type]))
    else:
        print("  - no matching artifacts")

    if args.purge_queue:
        queue_count = cleanup_queue_terminal_rows(days=args.days, dry_run=bool(args.dry_run))
        action = "matched" if args.dry_run else "deleted"
        print("Queue retention summary | %s=%s" % (action, queue_count))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

