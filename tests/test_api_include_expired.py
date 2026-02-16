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
    def __init__(self, data: list[dict[str, Any]], count: int | None = None) -> None:
        self.data = data
        self.count = count


class _FakeRpcRequest:
    def execute(self):
        raise RuntimeError("RPC unavailable for test")


class _FakeSupabaseQuery:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self._range_start = 0
        self._range_end = len(rows) - 1
        self._count_enabled = False

    def select(self, _columns: str, count: str | None = None):
        self._count_enabled = count == "exact"
        return self

    def in_(self, column: str, values: list[Any]):
        allowed = set(values)
        self._rows = [row for row in self._rows if row.get(column) in allowed]
        return self

    def eq(self, column: str, value: Any):
        self._rows = [row for row in self._rows if row.get(column) == value]
        return self

    def order(self, _column: str, desc: bool = False, nullsfirst: bool = False):  # noqa: ARG002
        return self

    def range(self, start: int, end: int):
        self._range_start = start
        self._range_end = end
        return self

    def execute(self):
        rows = self._rows[self._range_start : self._range_end + 1]
        count = len(self._rows) if self._count_enabled else None
        return _FakeSupabaseResponse(data=rows, count=count)


class _FakeSupabaseClient:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def rpc(self, _function_name: str, _params: dict[str, Any] | None = None):
        return _FakeRpcRequest()

    def table(self, _name: str):
        return _FakeSupabaseQuery(list(self._rows))


def _rows() -> list[dict[str, Any]]:
    return [
        {
            "title": "Active Job",
            "ministry_department": "Dept A",
            "bps_scale": "BPS-17",
            "city": "Islamabad",
            "deadline": "2026-04-01",
            "education_required": "BS",
            "experience_years": 2,
            "source_link": "https://example.gov.pk/jobs/active",
            "source_type": "official_website",
            "raw_text": "active text",
            "language": "en",
            "status": "active",
            "is_minimal": False,
            "extraction_error": False,
            "raw_source": "x",
            "created_at": "2026-02-10T00:00:00+00:00",
            "updated_at": "2026-02-10T00:00:00+00:00",
        },
        {
            "title": "Expired Job",
            "ministry_department": "Dept B",
            "bps_scale": "BPS-16",
            "city": "Lahore",
            "deadline": "2025-01-01",
            "education_required": "BA",
            "experience_years": 1,
            "source_link": "https://example.gov.pk/jobs/expired",
            "source_type": "aggregator",
            "raw_text": "expired text",
            "language": "en",
            "status": "expired",
            "is_minimal": True,
            "extraction_error": False,
            "raw_source": "y",
            "created_at": "2026-02-09T00:00:00+00:00",
            "updated_at": "2026-02-09T00:00:00+00:00",
        },
    ]


def test_include_expired_false_filters_out_expired(monkeypatch) -> None:
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: _FakeSupabaseClient(_rows()))
    client = TestClient(app)

    response = client.get("/jobs/search")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert [row["status"] for row in payload["results"]] == ["active"]


def test_include_expired_true_returns_expired_rows(monkeypatch) -> None:
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: _FakeSupabaseClient(_rows()))
    client = TestClient(app)

    response = client.get("/jobs/search", params={"include_expired": "true"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    statuses = {row["status"] for row in payload["results"]}
    assert statuses == {"active", "expired"}


def test_include_minimal_false_filters_out_basic_rows(monkeypatch) -> None:
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: _FakeSupabaseClient(_rows()))
    client = TestClient(app)

    response = client.get("/jobs/search", params={"include_expired": "true", "include_minimal": "false"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert [row["source_link"] for row in payload["results"]] == ["https://example.gov.pk/jobs/active"]
