from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from database.supabase_client import get_supabase_client

SAVED_SEARCH_COLUMNS = (
    "id,user_id,name,query_json,"
    "notify_enabled,notify_email,frequency,last_notified_at,"
    "user_email,created_at,updated_at"
)


def _require_client():
    client = get_supabase_client()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY.",
        )
    return client


def _extract_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        data = response.get("data") or []
    else:
        data = getattr(response, "data", None) or []
    return [dict(item) for item in data]


def create_saved_search(
    *,
    user_id: str,
    name: str,
    query_json: dict[str, Any],
    user_email: str | None = None,
) -> dict[str, Any]:
    client = _require_client()
    payload = {
        "user_id": user_id,
        "name": name,
        "query_json": query_json,
    }
    if user_email:
        payload["user_email"] = user_email

    response = client.table("saved_searches").insert(payload).execute()
    rows = _extract_rows(response)
    if not rows:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to save search")
    return rows[0]


def list_saved_searches(*, user_id: str) -> list[dict[str, Any]]:
    client = _require_client()
    response = (
        client.table("saved_searches")
        .select(SAVED_SEARCH_COLUMNS)
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    return _extract_rows(response)


def update_saved_search(
    *,
    user_id: str,
    saved_search_id: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    client = _require_client()
    lookup_response = (
        client.table("saved_searches")
        .select("id")
        .eq("id", saved_search_id)
        .eq("user_id", user_id)
        .execute()
    )
    if not _extract_rows(lookup_response):
        return None

    if updates:
        (
            client.table("saved_searches")
            .update(updates)
            .eq("id", saved_search_id)
            .eq("user_id", user_id)
            .execute()
        )

    updated_response = (
        client.table("saved_searches")
        .select(SAVED_SEARCH_COLUMNS)
        .eq("id", saved_search_id)
        .eq("user_id", user_id)
        .execute()
    )
    rows = _extract_rows(updated_response)
    if not rows:
        return None
    return rows[0]


def delete_saved_search(*, user_id: str, saved_search_id: str) -> bool:
    client = _require_client()
    lookup_response = (
        client.table("saved_searches")
        .select("id")
        .eq("id", saved_search_id)
        .eq("user_id", user_id)
        .execute()
    )
    if not _extract_rows(lookup_response):
        return False

    (
        client.table("saved_searches")
        .delete()
        .eq("id", saved_search_id)
        .eq("user_id", user_id)
        .execute()
    )
    return True
