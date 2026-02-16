from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import alerts.run_alerts as run_alerts


class _FakeResponse:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.data = data


class _FakeRpcRequest:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self._data = data

    def execute(self) -> _FakeResponse:
        return _FakeResponse(self._data)


class _FakeTableQuery:
    def __init__(self, client: "_FakeSupabaseClient", table_name: str) -> None:
        self._client = client
        self._table_name = table_name
        self._operation: str | None = None
        self._filters: list[tuple[str, Any]] = []
        self._payload: dict[str, Any] | None = None
        self._order_by: tuple[str, bool] | None = None

    def select(self, _columns: str):
        self._operation = "select"
        return self

    def order(self, key: str, desc: bool = False):
        self._order_by = (key, desc)
        return self

    def update(self, payload: dict[str, Any]):
        self._operation = "update"
        self._payload = dict(payload)
        return self

    def upsert(self, payload: dict[str, Any], on_conflict: str | None = None):
        self._operation = "upsert"
        self._payload = dict(payload)
        self._client.search_alert_upsert_conflicts.append(on_conflict)
        return self

    def eq(self, key: str, value: Any):
        self._filters.append((key, value))
        return self

    def execute(self) -> _FakeResponse:
        if self._table_name == "saved_searches":
            return self._execute_saved_searches()
        if self._table_name == "search_alert_state":
            return self._execute_search_alert_state()
        raise AssertionError(f"Unexpected table name: {self._table_name}")

    def _execute_saved_searches(self) -> _FakeResponse:
        rows = self._client.saved_searches

        filtered_rows: list[dict[str, Any]] = []
        matched_original_rows: list[dict[str, Any]] = []
        for row in rows:
            include = True
            for key, value in self._filters:
                if row.get(key) != value:
                    include = False
                    break
            if include:
                filtered_rows.append(dict(row))
                matched_original_rows.append(row)

        if self._operation == "select":
            if self._order_by is not None:
                key, desc = self._order_by
                filtered_rows.sort(key=lambda row: row.get(key) or "", reverse=desc)
            return _FakeResponse(filtered_rows)

        if self._operation == "update":
            assert self._payload is not None
            for row in matched_original_rows:
                row.update(self._payload)
                self._client.saved_search_updates.append({"id": row["id"], **self._payload})
            return _FakeResponse([dict(row) for row in matched_original_rows])

        raise AssertionError(f"Unsupported saved_searches operation: {self._operation}")

    def _execute_search_alert_state(self) -> _FakeResponse:
        rows = self._client.search_alert_state
        if self._operation == "select":
            return _FakeResponse([dict(row) for row in rows])

        if self._operation == "upsert":
            assert self._payload is not None
            saved_search_id = self._payload.get("saved_search_id")
            matched = None
            for row in rows:
                if row.get("saved_search_id") == saved_search_id:
                    matched = row
                    break
            if matched is None:
                rows.append(dict(self._payload))
            else:
                matched.update(self._payload)
            self._client.search_alert_upserts.append(dict(self._payload))
            return _FakeResponse([dict(self._payload)])

        raise AssertionError(f"Unsupported search_alert_state operation: {self._operation}")


class _FakeSupabaseClient:
    def __init__(
        self,
        *,
        saved_searches: list[dict[str, Any]],
        search_alert_state: list[dict[str, Any]],
        rpc_payloads_by_query: dict[str, list[dict[str, Any]]],
    ) -> None:
        self.saved_searches = saved_searches
        self.search_alert_state = search_alert_state
        self.rpc_payloads_by_query = rpc_payloads_by_query
        self.saved_search_updates: list[dict[str, Any]] = []
        self.search_alert_upserts: list[dict[str, Any]] = []
        self.search_alert_upsert_conflicts: list[str | None] = []
        self.rpc_calls: list[dict[str, Any]] = []

    def table(self, table_name: str) -> _FakeTableQuery:
        return _FakeTableQuery(self, table_name)

    def rpc(self, function_name: str, params: dict[str, Any]) -> _FakeRpcRequest:
        assert function_name == "search_jobs"
        self.rpc_calls.append(dict(params))
        key = str(params.get("p_q") or "")
        return _FakeRpcRequest(self.rpc_payloads_by_query.get(key, []))


def test_daily_digest_groups_saved_searches_by_recipient(monkeypatch, tmp_path: Path) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    fake_client = _FakeSupabaseClient(
        saved_searches=[
            {
                "id": "daily-1",
                "user_id": "user-1",
                "name": "IT Islamabad",
                "query_json": {"q": "it"},
                "notify_enabled": True,
                "notify_email": "user@example.com",
                "frequency": "daily",
                "last_notified_at": None,
                "user_email": "user@example.com",
                "created_at": now_iso,
            },
            {
                "id": "daily-2",
                "user_id": "user-1",
                "name": "Finance Islamabad",
                "query_json": {"q": "finance"},
                "notify_enabled": True,
                "notify_email": "user@example.com",
                "frequency": "daily",
                "last_notified_at": None,
                "user_email": "user@example.com",
                "created_at": now_iso,
            },
        ],
        search_alert_state=[],
        rpc_payloads_by_query={
            "it": [
                {
                    "title": "Assistant Director IT",
                    "ministry_department": "Ministry of IT",
                    "city": "Islamabad",
                    "deadline": "2026-03-10",
                    "source_link": "https://example.gov.pk/jobs/it-1",
                }
            ],
            "finance": [
                {
                    "title": "Accounts Officer",
                    "ministry_department": "Finance Division",
                    "city": "Islamabad",
                    "deadline": "2026-03-11",
                    "source_link": "https://example.gov.pk/jobs/fin-1",
                }
            ],
        },
    )

    sent_messages: list[dict[str, Any]] = []

    def _fake_send_email(to: str, subject: str, html: str, text: str | None = None) -> dict[str, Any]:
        sent_messages.append({"to": to, "subject": subject, "html": html, "text": text})
        return {"id": "email-1"}

    monkeypatch.setattr(run_alerts, "get_supabase_client", lambda: fake_client)
    monkeypatch.setattr(run_alerts, "send_email", _fake_send_email)
    monkeypatch.setattr(run_alerts, "ALERTS_LAST_RUN_PATH", tmp_path / "alerts_last_run.json")

    exit_code = run_alerts.run_alerts(frequency_filter="daily")
    assert exit_code == 0

    assert len(sent_messages) == 1
    assert sent_messages[0]["to"] == "user@example.com"
    assert sent_messages[0]["subject"] == "Your daily jobs digest"
    assert "IT Islamabad" in sent_messages[0]["html"]
    assert "Finance Islamabad" in sent_messages[0]["html"]

    updated_ids = {row["id"] for row in fake_client.saved_search_updates}
    assert updated_ids == {"daily-1", "daily-2"}
    assert len(fake_client.search_alert_upserts) == 2

    summary_payload = json.loads((tmp_path / "alerts_last_run.json").read_text(encoding="utf-8"))
    assert summary_payload["daily_digest_emails_sent"] == 1
