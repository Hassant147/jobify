from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database import canonicalize


class _FakeCursor:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._row: tuple[str] | None = None

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def execute(self, _sql: str, params: dict[str, object]) -> None:
        fingerprint = str(params.get("p_fingerprint") or "").strip()
        mappings = self.state["fingerprint_to_id"]
        assert isinstance(mappings, dict)
        if fingerprint not in mappings:
            sequence = len(mappings) + 1
            mappings[fingerprint] = f"00000000-0000-0000-0000-{sequence:012d}"
        self.state["execute_calls"] += 1
        self._row = (str(mappings[fingerprint]),)

    def fetchone(self) -> tuple[str] | None:
        return self._row


class _FakeConnection:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.state)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_get_or_create_canonical_id_uses_same_id_for_same_fingerprint_with_cache(monkeypatch) -> None:
    state: dict[str, object] = {"fingerprint_to_id": {}, "execute_calls": 0}
    monkeypatch.setattr(
        canonicalize,
        "settings",
        SimpleNamespace(
            has_postgres_url=True,
            has_supabase_sdk=False,
            http_max_retries=0,
        ),
    )
    monkeypatch.setattr(canonicalize, "get_db_connection", lambda: _FakeConnection(state))

    cache: dict[str, str | None] = {}
    first = canonicalize.get_or_create_canonical_id(
        {
            "job_fingerprint": "abc123",
            "title": "Assistant Director",
            "ministry_department": "Ministry A",
            "city": "Islamabad",
            "deadline": "2026-04-01",
        },
        cache=cache,
        has_postgres_url=True,
        has_supabase_sdk=False,
    )
    second = canonicalize.get_or_create_canonical_id(
        {
            "job_fingerprint": "abc123",
            "title": "Assistant Director",
            "ministry_department": "Ministry A",
            "city": "Islamabad",
            "deadline": "2026-04-05",
        },
        cache=cache,
        has_postgres_url=True,
        has_supabase_sdk=False,
    )

    assert first is not None
    assert second == first
    assert state["execute_calls"] == 1

