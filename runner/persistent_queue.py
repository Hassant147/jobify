from __future__ import annotations

import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DATA_DIR = PROJECT_ROOT / "data"
QUEUE_DB_PATH = DATA_DIR / "queue.db"


@dataclass(frozen=True)
class QueueItem:
    id: int
    source_id: str
    source_link: str
    status: str
    first_seen: str
    last_seen: str
    claimed_at: str | None
    attempts: int
    last_error: str | None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_db_path(db_path: str | Path | None) -> Path:
    resolved = Path(db_path) if db_path is not None else QUEUE_DB_PATH
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    resolved = _resolve_db_path(db_path)
    conn = sqlite3.connect(resolved)
    conn.row_factory = sqlite3.Row
    return conn


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(str(row[1]) == column for row in rows)


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS queue_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            source_link TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'done', 'dead')),
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            claimed_at TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            UNIQUE(source_id, source_link)
        );
        """
    )
    if not _has_column(conn, "queue_items", "claimed_at"):
        conn.execute("ALTER TABLE queue_items ADD COLUMN claimed_at TEXT;")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_items_status ON queue_items(status);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_items_claimed_at ON queue_items(claimed_at);")


def enqueue(source_id: str, links: list[str], db_path: str | Path | None = None) -> tuple[int, int]:
    """Insert pending links into queue, deduplicated by source_id+source_link."""
    cleaned_links = [link.strip() for link in links if link and link.strip()]
    if not source_id.strip() or not cleaned_links:
        return 0, 0

    inserted = 0
    skipped = 0
    now = _utc_now()

    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        for link in cleaned_links:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO queue_items
                (source_id, source_link, status, first_seen, last_seen, claimed_at, attempts, last_error)
                VALUES (?, ?, 'pending', ?, ?, NULL, 0, NULL)
                """,
                (source_id, link, now, now),
            )

            if cursor.rowcount == 1:
                inserted += 1
            else:
                skipped += 1
                conn.execute(
                    "UPDATE queue_items SET last_seen = ? WHERE source_id = ? AND source_link = ?",
                    (now, source_id, link),
                )
        conn.commit()
    finally:
        conn.close()

    return inserted, skipped


def claim_batch(limit: int, db_path: str | Path | None = None) -> list[QueueItem]:
    """Claim pending rows by moving them to processing and returning claimed items."""
    batch_limit = max(0, int(limit))
    if batch_limit == 0:
        return []

    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        now = _utc_now()
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT id, source_id, source_link, status, first_seen, last_seen, claimed_at, attempts, last_error
            FROM queue_items
            WHERE status = 'pending'
            ORDER BY first_seen ASC, id ASC
            LIMIT ?
            """,
            (batch_limit,),
        ).fetchall()

        if not rows:
            conn.commit()
            return []

        claimed_ids = [row["id"] for row in rows]
        placeholders = ",".join("?" for _ in claimed_ids)
        conn.execute(
            f"""
            UPDATE queue_items
            SET status = 'processing', claimed_at = ?, last_seen = ?
            WHERE id IN ({placeholders})
            """,
            (now, now, *claimed_ids),
        )
        conn.commit()

        claimed_rows = conn.execute(
            f"""
            SELECT id, source_id, source_link, status, first_seen, last_seen, claimed_at, attempts, last_error
            FROM queue_items
            WHERE id IN ({placeholders})
            ORDER BY first_seen ASC, id ASC
            """,
            tuple(claimed_ids),
        ).fetchall()

        return [
            QueueItem(
                id=int(row["id"]),
                source_id=str(row["source_id"]),
                source_link=str(row["source_link"]),
                status=str(row["status"]),
                first_seen=str(row["first_seen"]),
                last_seen=str(row["last_seen"]),
                claimed_at=row["claimed_at"],
                attempts=int(row["attempts"]),
                last_error=row["last_error"],
            )
            for row in claimed_rows
        ]
    finally:
        conn.close()


def mark_done(item_id: int, db_path: str | Path | None = None) -> None:
    """Mark queue item as completed."""
    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        conn.execute(
            "UPDATE queue_items SET status = 'done', last_seen = ?, claimed_at = NULL, last_error = NULL WHERE id = ?",
            (_utc_now(), item_id),
        )
        conn.commit()
    finally:
        conn.close()


def mark_failed(item_id: int, error: str, db_path: str | Path | None = None) -> None:
    """Increment attempts and requeue item unless it reaches dead-letter threshold."""
    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        row = conn.execute(
            "SELECT attempts FROM queue_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        if row is None:
            conn.commit()
            return

        attempts = int(row["attempts"]) + 1
        status = "dead" if attempts >= 3 else "pending"
        conn.execute(
            """
            UPDATE queue_items
            SET attempts = ?, status = ?, last_error = ?, last_seen = ?, claimed_at = NULL
            WHERE id = ?
            """,
            (attempts, status, (error or "")[:2000], _utc_now(), item_id),
        )
        conn.commit()
    finally:
        conn.close()


def release(item_id: int, reason: str, db_path: str | Path | None = None) -> None:
    """Release a claimed item back to pending without incrementing attempts."""
    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        conn.execute(
            """
            UPDATE queue_items
            SET status = 'pending', last_error = ?, last_seen = ?, claimed_at = NULL
            WHERE id = ? AND status = 'processing'
            """,
            ((reason or "")[:2000], _utc_now(), item_id),
        )
        conn.commit()
    finally:
        conn.close()


def recover_stale_processing(
    max_age_minutes: int = 30,
    db_path: str | Path | None = None,
) -> int:
    """Move stale processing items back to pending without resetting attempts."""
    max_age = max(1, int(max_age_minutes))
    threshold = (datetime.now(timezone.utc) - timedelta(minutes=max_age)).isoformat()

    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        cursor = conn.execute(
            """
            UPDATE queue_items
            SET status = 'pending', last_seen = ?, claimed_at = NULL
            WHERE status = 'processing'
              AND claimed_at IS NOT NULL
              AND claimed_at < ?
            """,
            (_utc_now(), threshold),
        )
        conn.commit()
        return int(cursor.rowcount or 0)
    finally:
        conn.close()


def clear_queue(db_path: str | Path | None = None) -> int:
    """Delete all queue rows and return number of removed items."""
    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        cursor = conn.execute("DELETE FROM queue_items")
        conn.commit()
        return int(cursor.rowcount or 0)
    finally:
        conn.close()


def get_queue_status_counts(
    since_first_seen: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    """Return counts grouped by status, optionally constrained by first_seen lower bound."""
    conn = _connect(db_path)
    try:
        _ensure_schema(conn)
        if since_first_seen is None:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM queue_items GROUP BY status ORDER BY status"
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT status, COUNT(*) AS cnt
                FROM queue_items
                WHERE first_seen >= ?
                GROUP BY status
                ORDER BY status
                """,
                (since_first_seen,),
            ).fetchall()
        return {str(row["status"]): int(row["cnt"]) for row in rows}
    finally:
        conn.close()
