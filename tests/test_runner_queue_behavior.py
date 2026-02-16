from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import ContentType, JobCandidate, SourceType
from runner import run_all
from runner.persistent_queue import QueueItem


class _FakeCrawler:
    __name__ = "FakeCrawler"


def _make_candidate(source_link: str = "https://example.gov.pk/job/1") -> JobCandidate:
    return JobCandidate(
        source_link=source_link,
        source_type=SourceType.OFFICIAL_WEBSITE,
        content_type=ContentType.TEXT,
        raw_text="Sample listing text",
        title_hint="Sample Job",
    )


def _make_queue_item(source_link: str = "https://example.gov.pk/job/1") -> QueueItem:
    return QueueItem(
        id=1,
        source_id="fakecrawler",
        source_link=source_link,
        status="processing",
        first_seen="2026-01-01T00:00:00+00:00",
        last_seen="2026-01-01T00:00:00+00:00",
        claimed_at="2026-01-01T00:00:00+00:00",
        attempts=0,
        last_error=None,
    )


def _patch_common_runner_flow(monkeypatch, candidate: JobCandidate, queue_item: QueueItem) -> None:
    monkeypatch.setattr(run_all, "discover_crawlers", lambda: [_FakeCrawler])
    monkeypatch.setattr(
        run_all,
        "load_source_registry",
        lambda: (_ for _ in ()).throw(run_all.SourceRegistryError("registry unavailable")),
    )
    monkeypatch.setattr(run_all, "_maybe_reset_queue_on_start", lambda logger: 0)
    monkeypatch.setattr(run_all, "recover_stale_processing", lambda max_age_minutes=30: 0)
    monkeypatch.setattr(
        run_all,
        "run_crawler",
        lambda _crawler_cls, source=None: {
            "crawler": "FakeCrawler",
            "status": "ok",
            "candidates": [candidate],
            "job_candidates": 1,
            "error": None,
        },
    )
    monkeypatch.setattr(run_all, "enqueue", lambda source_id, links: (1, 0))
    monkeypatch.setattr(run_all, "claim_batch", lambda limit: [queue_item])
    monkeypatch.setattr(
        run_all,
        "_artifact_payload_from_queue_item",
        lambda item, source_by_id, listing_candidate, detail_fetcher, logger: (
            {
                "source_link": candidate.source_link,
                "source_id": queue_item.source_id,
                "base_domain": "example.gov.pk",
                "content_type": "html",
                "content_hash": "artifact-hash",
                "raw_text": candidate.raw_text,
                "media_url": None,
                "http_status": 200,
                "fetch_error": None,
            },
            candidate,
        ),
    )
    monkeypatch.setattr(
        run_all,
        "get_queue_status_counts",
        lambda since_first_seen=None: {"pending": 1} if since_first_seen else {"pending": 1},
    )
    monkeypatch.setattr(run_all, "get_existing_job_state", lambda _source_link: None)
    monkeypatch.setattr(run_all, "touch_job_timestamps", lambda _source_link: True)


def test_crawl_only_without_db_and_ai_skips_processing_and_keeps_queue_pending(monkeypatch) -> None:
    candidate = _make_candidate()
    queue_item = _make_queue_item()
    _patch_common_runner_flow(monkeypatch, candidate, queue_item)

    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="crawl-only"),
            has_db=False,
            has_ai=False,
        ),
    )

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []
    claim_calls: list[int] = []
    artifact_store_calls: list[bool] = []

    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))
    monkeypatch.setattr(run_all, "claim_batch", lambda limit: claim_calls.append(limit) or [queue_item])
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: artifact_store_calls.append(True) or "inserted")

    exit_code = run_all.main()

    assert exit_code == 0
    assert mark_done_calls == []
    assert mark_failed_calls == []
    assert claim_calls == []
    assert artifact_store_calls == []


def test_db_present_artifact_persist_success_marks_done(monkeypatch) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/2")
    queue_item = _make_queue_item("https://example.gov.pk/job/2")
    _patch_common_runner_flow(monkeypatch, candidate, queue_item)

    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="db-only"),
            has_db=True,
            has_ai=False,
        ),
    )

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []

    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: "inserted")

    exit_code = run_all.main()

    assert exit_code == 0
    assert mark_done_calls == [queue_item.id]
    assert mark_failed_calls == []


def test_artifact_persist_failure_marks_failed(monkeypatch) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/3")
    queue_item = _make_queue_item("https://example.gov.pk/job/3")
    _patch_common_runner_flow(monkeypatch, candidate, queue_item)

    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="db-only"),
            has_db=True,
            has_ai=False,
        ),
    )

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []

    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: None)

    exit_code = run_all.main()

    assert exit_code == 0
    assert mark_done_calls == []
    assert len(mark_failed_calls) == 1
    assert mark_failed_calls[0][0] == queue_item.id
    assert "artifact persistence failed" in mark_failed_calls[0][1]


def test_extract_now_unchanged_content_hash_skips_ai_and_store(monkeypatch) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/4")
    queue_item = _make_queue_item("https://example.gov.pk/job/4")
    _patch_common_runner_flow(monkeypatch, candidate, queue_item)

    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="full"),
            has_db=True,
            has_ai=True,
        ),
    )

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []
    store_calls: list[bool] = []
    touch_calls: list[str] = []
    ai_calls: list[str] = []

    class _FakeAIProcessor:
        def process_candidate(self, _candidate):
            ai_calls.append("called")
            return run_all._fallback_record(_candidate)

    monkeypatch.setattr(run_all, "AIProcessor", lambda: _FakeAIProcessor())
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: "inserted")
    monkeypatch.setattr(
        run_all,
        "get_existing_job_state",
        lambda _source_link: SimpleNamespace(content_hash="artifact-hash"),
    )
    monkeypatch.setattr(
        run_all,
        "touch_job_timestamps",
        lambda source_link: touch_calls.append(source_link) or True,
    )
    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))
    monkeypatch.setattr(
        run_all,
        "store_job_with_result",
        lambda _record: store_calls.append(True) or {"success": True, "inserted": True, "backend": "postgres"},
    )

    exit_code = run_all.main(["--extract-now"])

    assert exit_code == 0
    assert ai_calls == []
    assert store_calls == []
    assert touch_calls == [candidate.source_link]
    assert mark_done_calls == [queue_item.id]
    assert mark_failed_calls == []


def test_extract_now_store_failure_does_not_requeue(monkeypatch) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/5")
    queue_item = _make_queue_item("https://example.gov.pk/job/5")
    _patch_common_runner_flow(monkeypatch, candidate, queue_item)

    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="db-only"),
            has_db=True,
            has_ai=False,
        ),
    )

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []
    store_job_calls: list[bool] = []

    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: "inserted")
    monkeypatch.setattr(
        run_all,
        "store_job_with_result",
        lambda _record: store_job_calls.append(True) or {"success": False, "inserted": None, "backend": None},
    )

    exit_code = run_all.main(["--extract-now"])

    assert exit_code == 0
    assert store_job_calls == [True]
    assert mark_done_calls == [queue_item.id]
    assert mark_failed_calls == []


def test_queue_reset_on_start_is_refused_in_production(monkeypatch) -> None:
    class _FakeLogger:
        def __init__(self) -> None:
            self.messages: list[str] = []

        def warning(self, message: str, *args) -> None:
            rendered = message % args if args else message
            self.messages.append(rendered)

    logger = _FakeLogger()
    clear_calls: list[bool] = []

    monkeypatch.setenv("QUEUE_RESET_ON_START", "true")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setattr(run_all, "clear_queue", lambda: clear_calls.append(True) or 1)

    removed = run_all._maybe_reset_queue_on_start(logger)

    assert removed == 0
    assert clear_calls == []
    assert any("refused" in message for message in logger.messages)
