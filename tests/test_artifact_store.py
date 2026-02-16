from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import store_artifact as artifact_store


class _FakeCursor:
    def __init__(self, state: dict) -> None:
        self.state = state
        self._fetchone = None
        self.rowcount = 0

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, sql: str, params: dict) -> None:
        normalized_sql = " ".join(sql.lower().split())
        if normalized_sql.startswith("select id, raw_text, media_url, storage_path, http_status, fetch_error"):
            key = (params["source_link"], params["content_hash"])
            existing = self.state["by_key"].get(key)
            if existing is None:
                self._fetchone = None
                return
            self._fetchone = (
                existing["id"],
                existing.get("raw_text"),
                existing.get("media_url"),
                existing.get("storage_path"),
                existing.get("http_status"),
                existing.get("fetch_error"),
            )
            return

        if normalized_sql.startswith("insert into public.artifacts"):
            key = (params["source_link"], params["content_hash"])
            next_id = str(self.state["next_id"])
            self.state["next_id"] += 1
            self.state["by_key"][key] = {
                "id": next_id,
                "raw_text": params.get("raw_text"),
                "media_url": params.get("media_url"),
                "storage_path": params.get("storage_path"),
                "http_status": params.get("http_status"),
                "fetch_error": params.get("fetch_error"),
            }
            self._fetchone = (next_id,)
            return

        if normalized_sql.startswith("update public.artifacts set"):
            row_id = params["id"]
            for key, value in self.state["by_key"].items():
                if value["id"] == row_id:
                    value.update(
                        {
                            "raw_text": params.get("raw_text"),
                            "media_url": params.get("media_url"),
                            "storage_path": params.get("storage_path"),
                            "http_status": params.get("http_status"),
                            "fetch_error": params.get("fetch_error"),
                        }
                    )
                    self.rowcount = 1
                    return
            self.rowcount = 0
            return

        raise AssertionError(f"Unexpected SQL: {sql}")

    def fetchone(self):
        return self._fetchone


class _FakeConnection:
    def __init__(self, state: dict) -> None:
        self.state = state

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.state)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_store_artifact_dedupes_by_source_link_and_content_hash(monkeypatch) -> None:
    state = {"next_id": 1, "by_key": {}}
    monkeypatch.setattr(
        artifact_store,
        "settings",
        SimpleNamespace(has_postgres_url=True, has_supabase_sdk=False, http_max_retries=0),
    )
    monkeypatch.setattr(artifact_store, "get_db_connection", lambda: _FakeConnection(state))

    payload = {
        "source_link": "https://example.gov.pk/jobs/1",
        "source_id": "example_source",
        "base_domain": "example.gov.pk",
        "content_type": "html",
        "content_hash": "abc123",
        "raw_text": "hello world",
        "http_status": 200,
    }

    first = artifact_store.store_artifact(payload)
    second = artifact_store.store_artifact(payload)

    assert first == "inserted"
    assert second == "skipped"
