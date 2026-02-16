from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.main import app
import api.search as search_service


class _FakeSupabaseResponse:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.data = data


class _FakeRpcRequest:
    def __init__(self, data: list[dict[str, Any]] | None = None) -> None:
        self._data = data or []

    def execute(self):
        return _FakeSupabaseResponse(data=self._data)


class _FakeSupabaseClient:
    def __init__(self, rpc_payloads: dict[str, list[dict[str, Any]]]) -> None:
        self._rpc_payloads = rpc_payloads
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, function_name: str, params: dict[str, Any] | None = None):
        self.rpc_calls.append((function_name, dict(params or {})))
        return _FakeRpcRequest(data=self._rpc_payloads.get(function_name, []))


def test_facets_and_stats_return_503_when_supabase_missing(monkeypatch) -> None:
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: None)
    client = TestClient(app)

    paths = [
        "/jobs/facets/cities",
        "/jobs/facets/ministries",
        "/jobs/facets/source-types",
        "/jobs/stats",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 503
        assert "Supabase is not configured" in response.json()["detail"]


def test_facets_and_stats_use_rpc_payloads(monkeypatch) -> None:
    fake_client = _FakeSupabaseClient(
        rpc_payloads={
            "jobs_facets_cities": [
                {"city": "Islamabad", "count": 11},
                {"city": "Lahore", "count": 7},
            ],
            "jobs_facets_ministries": [
                {"ministry_department": "Ministry of IT", "count": 13},
                {"ministry_department": "Education Department", "count": 5},
            ],
            "jobs_facets_source_types": [
                {"source_type": "official_website", "count": 19},
                {"source_type": "aggregator", "count": 3},
            ],
            "jobs_stats": [
                {"total_jobs": 22, "active_jobs": 18, "expired_jobs": 2, "unknown_jobs": 2, "expiring_in_7_days": 4},
            ],
        }
    )
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: fake_client)

    client = TestClient(app)

    cities = client.get("/jobs/facets/cities")
    assert cities.status_code == 200
    assert cities.json()["results"] == [
        {"city": "Islamabad", "count": 11},
        {"city": "Lahore", "count": 7},
    ]

    ministries = client.get("/jobs/facets/ministries")
    assert ministries.status_code == 200
    assert ministries.json()["results"] == [
        {"ministry_department": "Ministry of IT", "count": 13},
        {"ministry_department": "Education Department", "count": 5},
    ]

    source_types = client.get("/jobs/facets/source-types")
    assert source_types.status_code == 200
    assert source_types.json()["results"] == [
        {"source_type": "official_website", "count": 19},
        {"source_type": "aggregator", "count": 3},
    ]

    stats = client.get("/jobs/stats")
    assert stats.status_code == 200
    assert stats.json() == {
        "total_jobs": 22,
        "active_jobs": 18,
        "expired_jobs": 2,
        "unknown_jobs": 2,
        "expiring_in_7_days": 4,
    }

    called_functions = [call[0] for call in fake_client.rpc_calls]
    assert "jobs_facets_cities" in called_functions
    assert "jobs_facets_ministries" in called_functions
    assert "jobs_facets_source_types" in called_functions
    assert "jobs_stats" in called_functions
