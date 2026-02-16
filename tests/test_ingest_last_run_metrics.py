from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from runner import run_all


def test_ingest_last_run_is_written_on_runner_failure(monkeypatch, tmp_path: Path) -> None:
    metrics_path = tmp_path / "ingest_last_run.json"
    usage_path = tmp_path / "groq_usage.json"
    usage_path.write_text(
        json.dumps({"date": "2026-02-15", "request_count": 7}),
        encoding="utf-8",
    )

    monkeypatch.setattr(run_all, "INGEST_LAST_RUN_PATH", metrics_path)
    monkeypatch.setattr(run_all, "GROQ_USAGE_PATH", usage_path)
    monkeypatch.setattr(
        run_all,
        "settings",
        SimpleNamespace(
            mode=SimpleNamespace(value="crawl-only"),
            has_db=False,
            has_ai=False,
        ),
    )

    def _raise_discovery_error():
        raise RuntimeError("boom")

    monkeypatch.setattr(run_all, "discover_crawlers", _raise_discovery_error)

    exit_code = run_all.main(["--profile", "hourly_fast", "--claim-limit", "150"])

    assert exit_code == 1
    assert metrics_path.exists()

    payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert payload["status"] == "failed"
    assert payload["profile"] == "hourly_fast"
    assert payload["claim_limit"] == 150
    assert payload["groq_requests_used_today"] == 7
    assert isinstance(payload.get("errors_sample"), list)
    assert len(payload["errors_sample"]) >= 1
