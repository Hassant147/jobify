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


def _sample_rows() -> list[dict[str, Any]]:
    return [
        {
            "id": 1,
            "title": "Assistant Director",
            "ministry_department": "Ministry of IT",
            "bps_scale": "BPS-17",
            "city": "Islamabad",
            "deadline": "2026-03-10",
            "education_required": "BS Computer Science",
            "experience_years": 3,
            "source_link": "https://example.gov.pk/jobs/1",
            "source_type": "official_website",
            "raw_text": "Assistant Director required for IT wing",
            "language": "en",
            "status": "active",
            "is_minimal": False,
            "canonical_id": "11111111-1111-1111-1111-111111111111",
            "extraction_error": False,
            "raw_source": "https://example.gov.pk/jobs/1",
            "created_at": "2026-02-10T10:00:00+00:00",
            "updated_at": "2026-02-10T10:00:00+00:00",
            "embedding": [0.1, 0.2, 0.3],
        },
        {
            "id": 2,
            "title": "Senior Analyst",
            "ministry_department": "Ministry of IT",
            "bps_scale": "BPS-18",
            "city": "Islamabad",
            "deadline": "2026-02-20",
            "education_required": "BS Computer Engineering",
            "experience_years": 5,
            "source_link": "https://example.gov.pk/jobs/2",
            "source_type": "official_website",
            "raw_text": "Senior Analyst for cybersecurity operations",
            "language": "en",
            "status": "active",
            "is_minimal": False,
            "canonical_id": "11111111-1111-1111-1111-111111111111",
            "extraction_error": False,
            "raw_source": "https://example.gov.pk/jobs/2",
            "created_at": "2026-02-11T10:00:00+00:00",
            "updated_at": "2026-02-11T10:00:00+00:00",
            "embedding": [0.2, 0.3, 0.4],
        },
        {
            "id": 3,
            "title": "Junior Clerk",
            "ministry_department": "Education Department",
            "bps_scale": "BPS-11",
            "city": "Lahore",
            "deadline": "2026-04-01",
            "education_required": "Intermediate",
            "experience_years": 1,
            "source_link": "https://example.gov.pk/jobs/3",
            "source_type": "aggregator",
            "raw_text": "Junior Clerk opening",
            "language": "en",
            "status": "unknown",
            "is_minimal": True,
            "canonical_id": "22222222-2222-2222-2222-222222222222",
            "extraction_error": False,
            "raw_source": "https://example.gov.pk/jobs/3",
            "created_at": "2026-02-12T10:00:00+00:00",
            "updated_at": "2026-02-12T10:00:00+00:00",
            "embedding": [0.5, 0.6, 0.7],
        },
    ]


class _FakeSupabaseResponse:
    def __init__(self, data: list[dict[str, Any]], count: int | None = None) -> None:
        self.data = data
        self.count = count


class _FakeRpcRequest:
    def __init__(self, data: list[dict[str, Any]] | None = None, error: Exception | None = None) -> None:
        self._data = data or []
        self._error = error

    def execute(self):
        if self._error is not None:
            raise self._error
        return _FakeSupabaseResponse(data=self._data)


class _FakeSupabaseQuery:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.operations: list[tuple] = []
        self._selected_columns: list[str] | None = None
        self._count_enabled = False
        self._range_start = 0
        self._range_end = len(rows) - 1
        self._sort_column: str | None = None
        self._sort_desc = False

    def select(self, columns: str, count: str | None = None):
        self.operations.append(("select", columns, count))
        self._selected_columns = [item.strip() for item in columns.split(",")]
        self._count_enabled = count == "exact"
        return self

    def ilike(self, column: str, pattern: str):
        self.operations.append(("ilike", column, pattern))
        needle = pattern.strip("%").lower()
        self._rows = [row for row in self._rows if needle in str(row.get(column, "")).lower()]
        return self

    def eq(self, column: str, value: Any):
        self.operations.append(("eq", column, value))
        self._rows = [row for row in self._rows if row.get(column) == value]
        return self

    def gte(self, column: str, value: Any):
        self.operations.append(("gte", column, value))
        self._rows = [row for row in self._rows if row.get(column) is not None and row.get(column) >= value]
        return self

    def in_(self, column: str, values: list[Any]):
        self.operations.append(("in", column, tuple(values)))
        allowed = set(values)
        self._rows = [row for row in self._rows if row.get(column) in allowed]
        return self

    def lte(self, column: str, value: Any):
        self.operations.append(("lte", column, value))
        self._rows = [row for row in self._rows if row.get(column) is not None and row.get(column) <= value]
        return self

    def text_search(self, _column: str, query: str, **_kwargs):
        self.operations.append(("text_search", query))
        needle = query.lower()
        self._rows = [row for row in self._rows if needle in str(row.get("raw_text", "")).lower()]
        return self

    def or_(self, expression: str):
        self.operations.append(("or", expression))
        parts = expression.split("*")
        needle = parts[1].lower() if len(parts) >= 3 else ""
        self._rows = [
            row
            for row in self._rows
            if needle in str(row.get("title", "")).lower() or needle in str(row.get("raw_text", "")).lower()
        ]
        return self

    def order(self, column: str, desc: bool = False, nullsfirst: bool = False):
        self.operations.append(("order", column, desc, nullsfirst))
        self._sort_column = column
        self._sort_desc = desc
        return self

    def range(self, start: int, end: int):
        self.operations.append(("range", start, end))
        self._range_start = start
        self._range_end = end
        return self

    def execute(self):
        rows = list(self._rows)
        if self._sort_column:
            sort_col = self._sort_column
            rows.sort(key=lambda row: row.get(sort_col) or "", reverse=self._sort_desc)

        total = len(rows) if self._count_enabled else None
        paged = rows[self._range_start : self._range_end + 1]

        if self._selected_columns is not None:
            projected = []
            for row in paged:
                projected.append({column: row.get(column) for column in self._selected_columns})
            paged = projected

        return _FakeSupabaseResponse(data=paged, count=total)


class _FakeSupabaseClient:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        rpc_payloads: dict[str, list[dict[str, Any]]] | None = None,
        rpc_errors: dict[str, Exception] | None = None,
    ) -> None:
        self._rows = rows
        self._rpc_payloads = rpc_payloads or {}
        self._rpc_errors = rpc_errors or {}
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []
        self.queries: list[_FakeSupabaseQuery] = []

    def rpc(self, function_name: str, params: dict[str, Any] | None = None):
        call_params = dict(params or {})
        self.rpc_calls.append((function_name, call_params))
        error = self._rpc_errors.get(function_name)
        data = self._rpc_payloads.get(function_name, [])
        return _FakeRpcRequest(data=data, error=error)

    def table(self, _name: str):
        query = _FakeSupabaseQuery(list(self._rows))
        self.queries.append(query)
        return query


def test_jobs_search_returns_503_when_supabase_missing(monkeypatch) -> None:
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: None)

    client = TestClient(app)
    response = client.get("/jobs/search")

    assert response.status_code == 503
    assert "Supabase is not configured" in response.json()["detail"]


def test_jobs_search_uses_rpc_when_available(monkeypatch) -> None:
    rpc_rows = [
        {
            "title": "Assistant Director",
            "ministry_department": "Ministry of IT",
            "bps_scale": "BPS-17",
            "city": "Islamabad",
            "deadline": "2026-03-10",
            "education_required": "BS Computer Science",
            "experience_years": 3,
            "source_link": "https://example.gov.pk/jobs/1",
            "source_type": "official_website",
            "raw_text": "Assistant Director required for IT wing",
            "language": "en",
            "status": "active",
            "is_minimal": True,
            "canonical_id": "11111111-1111-1111-1111-111111111111",
            "duplicate_count": 2,
            "extraction_error": False,
            "raw_source": "https://example.gov.pk/jobs/1",
            "created_at": "2026-02-10T10:00:00+00:00",
            "updated_at": "2026-02-10T10:00:00+00:00",
            "total_count": 2,
            "embedding": [0.1, 0.2],
        }
    ]
    fake_client = _FakeSupabaseClient(rows=_sample_rows(), rpc_payloads={"search_jobs": rpc_rows})
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: fake_client)

    client = TestClient(app)
    response = client.get(
        "/jobs/search",
        params={"q": "assistant", "page": 1, "page_size": 1, "sort": "newest"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["page"] == 1
    assert payload["page_size"] == 1
    assert payload["total"] == 2
    assert len(payload["results"]) == 1
    assert payload["results"][0]["source_link"] == "https://example.gov.pk/jobs/1"
    assert payload["results"][0]["canonical_id"] == "11111111-1111-1111-1111-111111111111"
    assert payload["results"][0]["duplicate_count"] == 2
    assert "embedding" not in payload["results"][0]

    assert len(fake_client.rpc_calls) == 1
    function_name, call_params = fake_client.rpc_calls[0]
    assert function_name == "search_jobs"
    assert call_params["p_q"] == "assistant"
    assert call_params["p_include_expired"] is False
    assert call_params["p_include_minimal"] is True
    assert call_params["p_page"] == 1
    assert call_params["p_page_size"] == 1
    assert fake_client.queries == []


def test_jobs_search_falls_back_to_postgrest_when_rpc_fails(monkeypatch) -> None:
    fake_client = _FakeSupabaseClient(
        rows=_sample_rows(),
        rpc_errors={"search_jobs": RuntimeError("function public.search_jobs does not exist")},
    )
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: fake_client)

    client = TestClient(app)
    response = client.get(
        "/jobs/search",
        params={
            "city": "Islamabad",
            "source_type": "official_website",
            "min_experience": 2,
            "max_experience": 5,
            "education": "Computer",
            "page": 2,
            "page_size": 1,
            "sort": "deadline_asc",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["page"] == 2
    assert payload["page_size"] == 1
    assert payload["total"] == 2
    assert len(payload["results"]) == 1
    assert payload["results"][0]["source_link"] == "https://example.gov.pk/jobs/1"
    assert "embedding" not in payload["results"][0]

    assert fake_client.rpc_calls, "Expected RPC to be attempted before fallback"
    assert fake_client.rpc_calls[0][0] == "search_jobs"
    assert fake_client.queries, "Expected PostgREST fallback query"
    operations = fake_client.queries[0].operations
    assert ("in", "status", ("active", "unknown")) in operations
    assert ("eq", "source_type", "official_website") in operations
    assert ("gte", "experience_years", 2) in operations
    assert ("lte", "experience_years", 5) in operations
    assert ("order", "deadline", False, False) in operations
    assert ("range", 1, 1) in operations


def test_jobs_by_canonical_id_returns_grouped_rows(monkeypatch) -> None:
    fake_client = _FakeSupabaseClient(rows=_sample_rows())
    monkeypatch.setattr(search_service, "get_supabase_client", lambda: fake_client)

    client = TestClient(app)
    response = client.get("/jobs/11111111-1111-1111-1111-111111111111")

    assert response.status_code == 200
    payload = response.json()
    assert payload["canonical_id"] == "11111111-1111-1111-1111-111111111111"
    assert payload["total"] == 2
    assert len(payload["results"]) == 2
    assert {item["source_link"] for item in payload["results"]} == {
        "https://example.gov.pk/jobs/1",
        "https://example.gov.pk/jobs/2",
    }
    assert {item["duplicate_count"] for item in payload["results"]} == {2}
