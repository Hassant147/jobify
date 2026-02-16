from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import ContentType, JobCandidate, JobRecord, SourceType
from runner import run_all
from runner.persistent_queue import QueueItem


class _FakeCrawler:
    __name__ = "FakeCrawler"


def _make_candidate(source_link: str = "https://example.gov.pk/job/collector") -> JobCandidate:
    return JobCandidate(
        source_link=source_link,
        source_type=SourceType.OFFICIAL_WEBSITE,
        content_type=ContentType.TEXT,
        raw_text="Collector payload text",
        title_hint="Collector Job",
    )


def _make_queue_item(source_link: str = "https://example.gov.pk/job/collector") -> QueueItem:
    return QueueItem(
        id=101,
        source_id="fakecrawler",
        source_link=source_link,
        status="processing",
        first_seen="2026-01-01T00:00:00+00:00",
        last_seen="2026-01-01T00:00:00+00:00",
        claimed_at="2026-01-01T00:00:00+00:00",
        attempts=0,
        last_error=None,
    )


def _patch_collector_flow(monkeypatch, candidate: JobCandidate, queue_item: QueueItem) -> None:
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
    monkeypatch.setattr(run_all, "get_queue_status_counts", lambda since_first_seen=None: {"pending": 1, "done": 0})
    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="full"),
            has_db=True,
            has_ai=True,
            collector_max_detail_fetch_per_run=5000,
        ),
    )


def test_collector_only_never_initializes_ai_processor(monkeypatch, tmp_path: Path) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/collector-1")
    queue_item = _make_queue_item("https://example.gov.pk/job/collector-1")
    _patch_collector_flow(monkeypatch, candidate, queue_item)
    metrics_path = tmp_path / "ingest_last_run.json"
    usage_path = tmp_path / "groq_usage.json"
    usage_path.write_text(
        json.dumps({"date": "2026-02-16", "request_count": 13}),
        encoding="utf-8",
    )
    monkeypatch.setattr(run_all, "INGEST_LAST_RUN_PATH", metrics_path)
    monkeypatch.setattr(run_all, "GROQ_USAGE_PATH", usage_path)

    ai_init_calls: list[str] = []
    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []

    monkeypatch.setattr(run_all, "AIProcessor", lambda: ai_init_calls.append("init") or None)
    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: "inserted")
    monkeypatch.setattr(
        run_all,
        "build_minimal_job_from_artifact",
        lambda _artifact: JobRecord(
            title="Collector Job",
            source_link=candidate.source_link,
            source_type=SourceType.OFFICIAL_WEBSITE,
            raw_text="Collector payload text",
            is_minimal=True,
            extraction_error=True,
        ),
    )
    monkeypatch.setattr(
        run_all,
        "store_minimal_job",
        lambda _record: {"success": True, "inserted": True, "backend": "postgres", "preserved_full": False},
    )
    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))

    exit_code = run_all.main(["--collector-only", "--extract-now"])

    assert exit_code == 0
    assert ai_init_calls == []
    assert mark_done_calls == [queue_item.id]
    assert mark_failed_calls == []

    payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert payload["collector_only"] is True
    assert payload["processed"] == 0
    assert payload["groq_requests_used_today"] == 13


def test_collector_only_marks_failed_when_minimal_persistence_fails(monkeypatch) -> None:
    candidate = _make_candidate("https://example.gov.pk/job/collector-2")
    queue_item = _make_queue_item("https://example.gov.pk/job/collector-2")
    _patch_collector_flow(monkeypatch, candidate, queue_item)

    mark_done_calls: list[int] = []
    mark_failed_calls: list[tuple[int, str]] = []

    monkeypatch.setattr(run_all, "store_artifact", lambda _payload: "inserted")
    monkeypatch.setattr(
        run_all,
        "build_minimal_job_from_artifact",
        lambda _artifact: JobRecord(
            title="Collector Job",
            source_link=candidate.source_link,
            source_type=SourceType.OFFICIAL_WEBSITE,
            raw_text="Collector payload text",
            is_minimal=True,
            extraction_error=True,
        ),
    )
    monkeypatch.setattr(
        run_all,
        "store_minimal_job",
        lambda _record: {"success": False, "inserted": None, "backend": None, "preserved_full": False},
    )
    monkeypatch.setattr(run_all, "mark_done", lambda item_id: mark_done_calls.append(item_id))
    monkeypatch.setattr(run_all, "mark_failed", lambda item_id, error: mark_failed_calls.append((item_id, error)))

    exit_code = run_all.main(["--collector-only"])

    assert exit_code == 0
    assert mark_done_calls == []
    assert len(mark_failed_calls) == 1
    assert mark_failed_calls[0][0] == queue_item.id
    assert "minimal job persistence failed" in mark_failed_calls[0][1]
