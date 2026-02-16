from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from runner.persistent_queue import claim_batch, enqueue, mark_failed, recover_stale_processing, release


def _read_status(db_path: Path, item_id: int) -> tuple[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT status, attempts FROM queue_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        assert row is not None
        return str(row[0]), int(row[1])
    finally:
        conn.close()


def test_enqueue_dedupe_works(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    inserted, skipped = enqueue(
        source_id="ppsc",
        links=[
            "https://example.com/jobs/1",
            "https://example.com/jobs/2",
            "https://example.com/jobs/1",
        ],
        db_path=db_path,
    )

    assert inserted == 2
    assert skipped == 1

    inserted_2, skipped_2 = enqueue(
        source_id="ppsc",
        links=["https://example.com/jobs/1", "https://example.com/jobs/2"],
        db_path=db_path,
    )

    assert inserted_2 == 0
    assert skipped_2 == 2


def test_claim_batch_changes_status_to_processing(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    enqueue(
        source_id="njp",
        links=["https://example.com/a", "https://example.com/b"],
        db_path=db_path,
    )

    claimed = claim_batch(limit=1, db_path=db_path)
    assert len(claimed) == 1
    assert claimed[0].status == "processing"
    assert claimed[0].claimed_at is not None

    status, attempts = _read_status(db_path, claimed[0].id)
    assert status == "processing"
    assert attempts == 0


def test_mark_failed_retries_then_dead_after_three_attempts(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    enqueue(source_id="hec", links=["https://example.com/job/9"], db_path=db_path)

    first = claim_batch(limit=1, db_path=db_path)
    assert len(first) == 1
    item_id = first[0].id

    mark_failed(item_id, "error-1", db_path=db_path)
    status_1, attempts_1 = _read_status(db_path, item_id)
    assert status_1 == "pending"
    assert attempts_1 == 1

    second = claim_batch(limit=1, db_path=db_path)
    assert len(second) == 1
    assert second[0].id == item_id
    mark_failed(item_id, "error-2", db_path=db_path)
    status_2, attempts_2 = _read_status(db_path, item_id)
    assert status_2 == "pending"
    assert attempts_2 == 2

    third = claim_batch(limit=1, db_path=db_path)
    assert len(third) == 1
    assert third[0].id == item_id
    mark_failed(item_id, "error-3", db_path=db_path)
    status_3, attempts_3 = _read_status(db_path, item_id)
    assert status_3 == "dead"
    assert attempts_3 == 3

    assert claim_batch(limit=1, db_path=db_path) == []


def test_recover_stale_processing_moves_old_rows_back_to_pending(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    enqueue(source_id="ppsc", links=["https://example.com/job/stale"], db_path=db_path)
    claimed = claim_batch(limit=1, db_path=db_path)
    assert len(claimed) == 1
    item_id = claimed[0].id

    stale_time = (datetime.now(timezone.utc) - timedelta(minutes=90)).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE queue_items SET claimed_at = ?, status = 'processing' WHERE id = ?",
            (stale_time, item_id),
        )
        conn.commit()
    finally:
        conn.close()

    recovered = recover_stale_processing(max_age_minutes=30, db_path=db_path)
    assert recovered == 1

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT status, attempts, claimed_at FROM queue_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "pending"
        assert int(row[1]) == 0
        assert row[2] is None
    finally:
        conn.close()


def test_release_moves_processing_back_to_pending_without_attempt_increment(tmp_path: Path) -> None:
    db_path = tmp_path / "queue.db"
    enqueue(source_id="fpsc", links=["https://example.com/job/release"], db_path=db_path)
    claimed = claim_batch(limit=1, db_path=db_path)
    assert len(claimed) == 1
    item_id = claimed[0].id

    release(item_id, "db unavailable", db_path=db_path)

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT status, attempts, claimed_at, last_error FROM queue_items WHERE id = ?",
            (item_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "pending"
        assert int(row[1]) == 0
        assert row[2] is None
        assert row[3] == "db unavailable"
    finally:
        conn.close()
