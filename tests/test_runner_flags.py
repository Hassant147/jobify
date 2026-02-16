from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from runner import run_all


class _FakeCrawler:
    __name__ = "FakeCrawler"


@pytest.mark.parametrize("flag", ["--skip-enqueue", "--process-only"])
def test_process_only_flags_skip_stage_a_crawler_execution(monkeypatch, flag: str) -> None:
    run_crawler_calls: list[str] = []
    claim_calls: list[int] = []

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
        lambda crawler_cls, source=None: run_crawler_calls.append(crawler_cls.__name__) or {
            "crawler": "FakeCrawler",
            "status": "ok",
            "candidates": [],
            "job_candidates": 0,
            "error": None,
        },
    )
    monkeypatch.setattr(run_all, "claim_batch", lambda limit: claim_calls.append(limit) or [])
    monkeypatch.setattr(run_all, "get_queue_status_counts", lambda since_first_seen=None: {})
    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="crawl-only"),
            has_db=False,
            has_ai=False,
        ),
    )

    exit_code = run_all.main([flag])

    assert exit_code == 0
    assert run_crawler_calls == []
    assert claim_calls == []


def test_no_ai_alias_sets_collector_only_flag() -> None:
    parsed = run_all._parse_args(["--no-ai"])
    assert parsed.collector_only is True
