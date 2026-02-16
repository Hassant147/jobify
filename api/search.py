from __future__ import annotations

from typing import Any, Literal

from core.config import get_logger
from database.supabase_client import get_supabase_client

from .schemas import (
    CityFacetItem,
    CityFacetResponse,
    JobSearchFilters,
    JobSearchResponse,
    JobSearchResultItem,
    JobStatsResponse,
    MinistryFacetItem,
    MinistryFacetResponse,
    SourceTypeFacetItem,
    SourceTypeFacetResponse,
)

JOB_SELECT_COLUMNS = ",".join(
    [
        "title",
        "ministry_department",
        "bps_scale",
        "city",
        "deadline",
        "education_required",
        "experience_years",
        "source_link",
        "source_type",
        "raw_text",
        "language",
        "status",
        "is_minimal",
        "canonical_id",
        "extraction_error",
        "raw_source",
        "created_at",
        "updated_at",
    ]
)

logger = get_logger("api.search")


class SupabaseNotConfiguredError(RuntimeError):
    pass


def _require_supabase_client():
    client = get_supabase_client()
    if client is None:
        raise SupabaseNotConfiguredError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY."
        )
    return client


def _normalize_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.strip().split())
    return cleaned or None


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _sanitize_or_query_term(term: str) -> str:
    # Keep expression-safe values for postgrest `or_` syntax.
    cleaned = term.replace(",", " ").replace("(", " ").replace(")", " ")
    cleaned = cleaned.replace("*", " ").replace("'", " ").replace('"', " ")
    return " ".join(cleaned.split())


def _apply_filters(query: Any, filters: JobSearchFilters) -> Any:
    if not filters.include_expired:
        try:
            query = query.in_("status", ["active", "unknown"])
        except AttributeError:
            query = query.or_("status.eq.active,status.eq.unknown")

    if not filters.include_minimal:
        query = query.eq("is_minimal", False)

    city = _normalize_optional(filters.city)
    if city:
        query = query.ilike("city", f"%{city}%")

    ministry = _normalize_optional(filters.ministry)
    if ministry:
        query = query.ilike("ministry_department", f"%{ministry}%")

    source_type = _normalize_optional(filters.source_type)
    if source_type:
        query = query.eq("source_type", source_type)

    if filters.min_experience is not None:
        query = query.gte("experience_years", filters.min_experience)

    if filters.max_experience is not None:
        query = query.lte("experience_years", filters.max_experience)

    education = _normalize_optional(filters.education)
    if education:
        query = query.ilike("education_required", f"%{education}%")

    if filters.deadline_from is not None:
        query = query.gte("deadline", filters.deadline_from.isoformat())

    if filters.deadline_to is not None:
        query = query.lte("deadline", filters.deadline_to.isoformat())

    return query


def _apply_sort(query: Any, sort: str) -> Any:
    if sort == "deadline_asc":
        return query.order("deadline", desc=False, nullsfirst=False)
    if sort == "deadline_desc":
        return query.order("deadline", desc=True, nullsfirst=False)
    return query.order("created_at", desc=True, nullsfirst=False)


def _apply_text_filter(query: Any, q: str, mode: Literal["fts", "ilike"]) -> Any:
    if mode == "fts":
        try:
            return query.text_search("raw_text", q, config="simple", type="plain")
        except TypeError:
            return query.text_search("raw_text", q, config="simple")

    safe_term = _sanitize_or_query_term(q)
    if not safe_term:
        return query
    pattern = f"*{safe_term}*"
    return query.or_(f"title.ilike.{pattern},raw_text.ilike.{pattern}")


def _extract_rows_and_total(response: Any) -> tuple[list[dict[str, Any]], int]:
    if isinstance(response, dict):
        rows = response.get("data") or []
        count = response.get("count")
    else:
        rows = getattr(response, "data", None) or []
        count = getattr(response, "count", None)

    if isinstance(count, int):
        total = count
    else:
        total = len(rows)

    return rows, total


def _run_search_postgrest(
    client: Any,
    filters: JobSearchFilters,
    text_mode: Literal["none", "fts", "ilike"],
) -> tuple[list[dict], int]:
    query = client.table("jobs").select(JOB_SELECT_COLUMNS, count="exact")
    query = _apply_filters(query, filters)

    q = _normalize_optional(filters.q)
    if q and text_mode != "none":
        query = _apply_text_filter(query, q=q, mode=text_mode)

    query = _apply_sort(query, filters.sort)
    start = (filters.page - 1) * filters.page_size
    end = start + filters.page_size - 1
    response = query.range(start, end).execute()
    return _extract_rows_and_total(response)


def _extract_rpc_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        rows = response.get("data") or []
    else:
        rows = getattr(response, "data", None) or []
    return [dict(row) for row in rows]


def _search_rpc_params(filters: JobSearchFilters) -> dict[str, Any]:
    return {
        "p_q": _normalize_optional(filters.q),
        "p_city": _normalize_optional(filters.city),
        "p_ministry": _normalize_optional(filters.ministry),
        "p_source_type": _normalize_optional(filters.source_type),
        "p_min_experience": filters.min_experience,
        "p_max_experience": filters.max_experience,
        "p_education": _normalize_optional(filters.education),
        "p_deadline_from": filters.deadline_from.isoformat() if filters.deadline_from else None,
        "p_deadline_to": filters.deadline_to.isoformat() if filters.deadline_to else None,
        "p_sort": filters.sort,
        "p_include_expired": bool(filters.include_expired),
        "p_include_minimal": bool(filters.include_minimal),
        "p_page": filters.page,
        "p_page_size": filters.page_size,
    }


def _run_search_rpc(client: Any, filters: JobSearchFilters) -> tuple[list[dict], int]:
    response = client.rpc("search_jobs", _search_rpc_params(filters)).execute()
    rows = _extract_rpc_rows(response)

    total = _coerce_int(rows[0].get("total_count"), default=len(rows)) if rows else 0
    cleaned_rows = []
    for row in rows:
        row_copy = dict(row)
        row_copy.pop("total_count", None)
        cleaned_rows.append(row_copy)

    return cleaned_rows, total


def _fetch_duplicate_count(client: Any, canonical_id: str) -> int | None:
    try:
        response = (
            client.table("jobs")
            .select("id", count="exact")
            .eq("canonical_id", canonical_id)
            .range(0, 0)
            .execute()
        )
    except Exception as exc:
        logger.warning("duplicate_count lookup failed | canonical_id=%s | error=%s", canonical_id, exc)
        return None

    _rows, total = _extract_rows_and_total(response)
    return total if total > 0 else None


def _attach_duplicate_counts(client: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique_canonical_ids = {
        str(row.get("canonical_id") or "").strip()
        for row in rows
        if str(row.get("canonical_id") or "").strip() and row.get("duplicate_count") in (None, "")
    }
    if not unique_canonical_ids:
        return rows

    count_map: dict[str, int | None] = {}
    for canonical_id in unique_canonical_ids:
        count_map[canonical_id] = _fetch_duplicate_count(client, canonical_id)

    hydrated: list[dict[str, Any]] = []
    for row in rows:
        row_copy = dict(row)
        canonical_id = str(row_copy.get("canonical_id") or "").strip()
        if canonical_id:
            existing_count = row_copy.get("duplicate_count")
            if existing_count in (None, ""):
                row_copy["duplicate_count"] = count_map.get(canonical_id)
        hydrated.append(row_copy)
    return hydrated


def search_jobs(filters: JobSearchFilters) -> JobSearchResponse:
    client = _require_supabase_client()

    rows: list[dict[str, Any]]
    total: int
    try:
        rows, total = _run_search_rpc(client, filters)
    except Exception as exc:
        logger.warning("search_jobs RPC failed; falling back to PostgREST query | error=%s", exc)
        q = _normalize_optional(filters.q)
        if q:
            try:
                rows, total = _run_search_postgrest(client, filters, text_mode="fts")
            except Exception as fallback_exc:
                logger.warning("PostgREST FTS search failed; falling back to ilike | error=%s", fallback_exc)
                rows, total = _run_search_postgrest(client, filters, text_mode="ilike")
        else:
            rows, total = _run_search_postgrest(client, filters, text_mode="none")

    rows = _attach_duplicate_counts(client, rows)
    result_items = [JobSearchResultItem.model_validate(row) for row in rows]
    return JobSearchResponse(
        page=filters.page,
        page_size=filters.page_size,
        total=total,
        results=result_items,
    )


def get_jobs_by_canonical_id(canonical_id: str, limit: int = 500) -> tuple[list[JobSearchResultItem], int]:
    client = _require_supabase_client()
    normalized_canonical_id = _normalize_optional(canonical_id)
    if not normalized_canonical_id:
        return [], 0

    capped_limit = max(1, min(int(limit), 500))
    response = (
        client.table("jobs")
        .select(JOB_SELECT_COLUMNS, count="exact")
        .eq("canonical_id", normalized_canonical_id)
        .order("created_at", desc=True, nullsfirst=False)
        .range(0, capped_limit - 1)
        .execute()
    )
    rows, total = _extract_rows_and_total(response)
    duplicate_count = total if total > 0 else None

    hydrated_rows: list[dict[str, Any]] = []
    for row in rows:
        row_copy = dict(row)
        row_copy["canonical_id"] = normalized_canonical_id
        row_copy["duplicate_count"] = duplicate_count
        hydrated_rows.append(row_copy)

    return [JobSearchResultItem.model_validate(row) for row in hydrated_rows], total


def _run_rpc(function_name: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    client = _require_supabase_client()
    request_params = params or {}
    response = client.rpc(function_name, request_params).execute()
    return _extract_rpc_rows(response)


def get_city_facets() -> CityFacetResponse:
    rows = _run_rpc("jobs_facets_cities")
    results: list[CityFacetItem] = []
    for row in rows:
        city = _normalize_optional(row.get("city"))
        if city:
            results.append(CityFacetItem(city=city, count=_coerce_int(row.get("count"))))
    return CityFacetResponse(results=results)


def get_ministry_facets() -> MinistryFacetResponse:
    rows = _run_rpc("jobs_facets_ministries")
    results: list[MinistryFacetItem] = []
    for row in rows:
        ministry = _normalize_optional(row.get("ministry_department"))
        if ministry:
            results.append(
                MinistryFacetItem(
                    ministry_department=ministry,
                    count=_coerce_int(row.get("count")),
                )
            )
    return MinistryFacetResponse(results=results)


def get_source_type_facets() -> SourceTypeFacetResponse:
    rows = _run_rpc("jobs_facets_source_types")
    results: list[SourceTypeFacetItem] = []
    for row in rows:
        source_type = _normalize_optional(row.get("source_type"))
        if source_type:
            results.append(
                SourceTypeFacetItem(
                    source_type=source_type,
                    count=_coerce_int(row.get("count")),
                )
            )
    return SourceTypeFacetResponse(results=results)


def get_job_stats() -> JobStatsResponse:
    rows = _run_rpc("jobs_stats")
    first = rows[0] if rows else {}
    return JobStatsResponse(
        total_jobs=_coerce_int(first.get("total_jobs")),
        active_jobs=_coerce_int(first.get("active_jobs")),
        expired_jobs=_coerce_int(first.get("expired_jobs")),
        unknown_jobs=_coerce_int(first.get("unknown_jobs")),
        expiring_in_7_days=_coerce_int(first.get("expiring_in_7_days")),
    )
