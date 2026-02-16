from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api.auth import AuthenticatedUser, get_current_user
from api.main import app
import api.saved_searches as saved_search_service


class _FakeResponse:
    def __init__(self, data: list[dict[str, Any]]) -> None:
        self.data = data


class _FakeTableQuery:
    def __init__(self, store: dict[str, list[dict[str, Any]]], table_name: str) -> None:
        self._store = store
        self._table_name = table_name
        self._operation: str | None = None
        self._payload: dict[str, Any] | None = None
        self._filters: list[tuple[str, Any]] = []
        self._order_by: tuple[str, bool] | None = None

    def insert(self, payload: dict[str, Any]):
        self._operation = "insert"
        self._payload = dict(payload)
        return self

    def select(self, _columns: str):
        self._operation = "select"
        return self

    def delete(self):
        self._operation = "delete"
        return self

    def update(self, payload: dict[str, Any]):
        self._operation = "update"
        self._payload = dict(payload)
        return self

    def eq(self, key: str, value: Any):
        self._filters.append((key, value))
        return self

    def order(self, key: str, desc: bool = False):
        self._order_by = (key, desc)
        return self

    def execute(self):
        if self._table_name != "saved_searches":
            raise AssertionError(f"Unexpected table: {self._table_name}")

        rows = self._store["saved_searches"]
        if self._operation == "insert":
            assert self._payload is not None
            now_iso = datetime.now(timezone.utc).isoformat()
            row = {
                "id": f"saved-{len(rows) + 1}",
                "user_id": self._payload["user_id"],
                "name": self._payload["name"],
                "query_json": self._payload["query_json"],
                "user_email": self._payload.get("user_email"),
                "notify_enabled": True,
                "notify_email": None,
                "frequency": "instant",
                "last_notified_at": None,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            rows.append(row)
            return _FakeResponse([dict(row)])

        filtered_rows = []
        matched_original_rows = []
        for row in rows:
            include = True
            for key, value in self._filters:
                if row.get(key) != value:
                    include = False
                    break
            if include:
                filtered_rows.append(dict(row))
                matched_original_rows.append(row)

        if self._operation == "delete":
            deleted = filtered_rows
            for row in matched_original_rows:
                rows.remove(row)
            return _FakeResponse(deleted)

        if self._operation == "update":
            assert self._payload is not None
            now_iso = datetime.now(timezone.utc).isoformat()
            for row in matched_original_rows:
                row.update(self._payload)
                row["updated_at"] = now_iso
            return _FakeResponse([dict(row) for row in matched_original_rows])

        if self._operation == "select":
            if self._order_by is not None:
                key, desc = self._order_by
                filtered_rows.sort(key=lambda row: row.get(key) or "", reverse=desc)
            return _FakeResponse(filtered_rows)

        raise AssertionError(f"Unsupported operation: {self._operation}")


class _FakeSupabaseClient:
    def __init__(self, store: dict[str, list[dict[str, Any]]]) -> None:
        self._store = store

    def table(self, name: str) -> _FakeTableQuery:
        return _FakeTableQuery(self._store, name)


def _override_user(user_id: str):
    def _dep() -> AuthenticatedUser:
        return AuthenticatedUser(user_id=user_id)

    return _dep


def test_saved_searches_create_and_list_are_user_scoped(monkeypatch) -> None:
    store = {"saved_searches": []}
    fake_client = _FakeSupabaseClient(store)
    monkeypatch.setattr(saved_search_service, "get_supabase_client", lambda: fake_client)

    app.dependency_overrides[get_current_user] = _override_user("user-1")
    client = TestClient(app)

    create_response = client.post(
        "/saved-searches",
        json={
            "name": "Islamabad IT",
            "filters": {
                "q": "assistant director",
                "city": "Islamabad",
                "page_size": 20,
            },
        },
    )
    assert create_response.status_code == 200
    created = create_response.json()
    assert created["name"] == "Islamabad IT"
    assert created["user_id"] == "user-1"
    assert created["query_json"] == {
        "q": "assistant director",
        "city": "Islamabad",
        "page_size": 20,
    }
    assert created["notify_enabled"] is True
    assert created["notify_email"] is None
    assert created["frequency"] == "instant"
    assert created["last_notified_at"] is None

    store["saved_searches"].append(
        {
            "id": "saved-foreign",
            "user_id": "user-2",
            "name": "Other user's search",
            "query_json": {"q": "clerk"},
            "notify_enabled": True,
            "notify_email": None,
            "frequency": "instant",
            "last_notified_at": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    list_response = client.get("/saved-searches")
    assert list_response.status_code == 200
    payload = list_response.json()
    assert len(payload["results"]) == 1
    assert payload["results"][0]["user_id"] == "user-1"

    app.dependency_overrides.clear()


def test_saved_searches_delete_only_allows_owner(monkeypatch) -> None:
    store = {
        "saved_searches": [
            {
                "id": "saved-own",
                "user_id": "user-1",
                "name": "Own search",
                "query_json": {"city": "Islamabad"},
                "notify_enabled": True,
                "notify_email": None,
                "frequency": "instant",
                "last_notified_at": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "id": "saved-foreign",
                "user_id": "user-2",
                "name": "Foreign search",
                "query_json": {"city": "Lahore"},
                "notify_enabled": True,
                "notify_email": None,
                "frequency": "instant",
                "last_notified_at": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        ]
    }
    fake_client = _FakeSupabaseClient(store)
    monkeypatch.setattr(saved_search_service, "get_supabase_client", lambda: fake_client)

    app.dependency_overrides[get_current_user] = _override_user("user-1")
    client = TestClient(app)

    forbidden_delete = client.delete("/saved-searches/saved-foreign")
    assert forbidden_delete.status_code == 404

    own_delete = client.delete("/saved-searches/saved-own")
    assert own_delete.status_code == 200
    assert own_delete.json() == {"deleted": True}

    remaining_ids = {row["id"] for row in store["saved_searches"]}
    assert "saved-own" not in remaining_ids
    assert "saved-foreign" in remaining_ids

    app.dependency_overrides.clear()


def test_saved_searches_patch_updates_notification_settings(monkeypatch) -> None:
    store = {
        "saved_searches": [
            {
                "id": "saved-own",
                "user_id": "user-1",
                "name": "Own search",
                "query_json": {"city": "Islamabad"},
                "notify_enabled": True,
                "notify_email": None,
                "frequency": "instant",
                "last_notified_at": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }
    fake_client = _FakeSupabaseClient(store)
    monkeypatch.setattr(saved_search_service, "get_supabase_client", lambda: fake_client)

    app.dependency_overrides[get_current_user] = _override_user("user-1")
    client = TestClient(app)

    patch_response = client.patch(
        "/saved-searches/saved-own",
        json={
            "name": "Daily Islamabad alerts",
            "notify_enabled": True,
            "notify_email": "alerts@example.com",
            "frequency": "daily",
        },
    )
    assert patch_response.status_code == 200
    payload = patch_response.json()
    assert payload["name"] == "Daily Islamabad alerts"
    assert payload["notify_enabled"] is True
    assert payload["notify_email"] == "alerts@example.com"
    assert payload["frequency"] == "daily"

    clear_email_response = client.patch(
        "/saved-searches/saved-own",
        json={"notify_email": None},
    )
    assert clear_email_response.status_code == 200
    assert clear_email_response.json()["notify_email"] is None

    forbidden_response = client.patch(
        "/saved-searches/saved-foreign",
        json={"notify_enabled": False},
    )
    assert forbidden_response.status_code == 404

    app.dependency_overrides.clear()
