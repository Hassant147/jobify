from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.main import app
import api.main as api_main


def test_admin_endpoints_return_403_in_production(monkeypatch) -> None:
    monkeypatch.setenv("ENV", "production")
    client = TestClient(app)

    get_paths = (
        "/admin/queue",
        "/admin/crawl-errors",
        "/admin/alerts/last-run",
        "/admin/ingest/status",
        "/admin/sources/health",
        "/admin/sources/example_source/runs",
    )
    for path in get_paths:
        response = client.get(path)
        assert response.status_code == 403
        assert "admin key" in response.json()["detail"].lower()

    post_response = client.post("/admin/ingest/run")
    assert post_response.status_code == 403
    assert "admin key" in post_response.json()["detail"].lower()


def test_admin_source_health_endpoints_return_payload(monkeypatch) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setattr(
        api_main,
        "list_source_health",
        lambda window_hours=24: [
            {
                "source_id": "example_source",
                "last_status": "ok",
                "runs_last_24h": 2,
                "failed_last_24h": 0,
            }
        ],
    )
    monkeypatch.setattr(
        api_main,
        "list_source_runs",
        lambda source_id, limit=20: [
            {
                "source_id": source_id,
                "run_id": "run-1",
                "status": "ok",
            }
        ],
    )

    client = TestClient(app)

    health_response = client.get("/admin/sources/health")
    assert health_response.status_code == 200
    health_payload = health_response.json()
    assert health_payload["window_hours"] == 24
    assert health_payload["count"] == 1
    assert health_payload["sources"][0]["source_id"] == "example_source"

    runs_response = client.get("/admin/sources/example_source/runs")
    assert runs_response.status_code == 200
    runs_payload = runs_response.json()
    assert runs_payload["source_id"] == "example_source"
    assert runs_payload["count"] == 1
    assert runs_payload["runs"][0]["run_id"] == "run-1"
