from __future__ import annotations

import json
import os
import subprocess
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from core.config import get_logger, settings
from database.source_runs import list_source_health, list_source_runs
from runner.persistent_queue import get_queue_status_counts

from .schemas import (
    CanonicalJobGroupResponse,
    CityFacetResponse,
    HealthResponse,
    JobSearchFilters,
    JobSearchResponse,
    JobStatsResponse,
    MinistryFacetResponse,
    SavedSearchCreateRequest,
    SavedSearchDeleteResponse,
    SavedSearchItem,
    SavedSearchListResponse,
    SavedSearchUpdateRequest,
    SortOption,
    SourceTypeFacetResponse,
)
from .search import (
    SupabaseNotConfiguredError,
    get_jobs_by_canonical_id,
    get_city_facets,
    get_job_stats,
    get_ministry_facets,
    get_source_type_facets,
    search_jobs,
)
from .auth import AuthenticatedUser, get_current_user
from .saved_searches import create_saved_search, delete_saved_search, list_saved_searches, update_saved_search

logger = get_logger("api.main")

LOCAL_DEV_ORIGINS = [
    "http://localhost",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
]

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CRAWL_ERRORS_LOG_PATH = PROJECT_ROOT / "logs" / "crawling_errors.log"
ALERTS_LAST_RUN_PATH = PROJECT_ROOT / "data" / "alerts_last_run.json"
INGEST_LAST_RUN_PATH = PROJECT_ROOT / "data" / "ingest_last_run.json"


def _require_admin_access(request: Request) -> None:
    env = (os.getenv("ENV", "development") or "development").strip().lower()
    configured_key = (os.getenv("ADMIN_API_KEY") or "").strip()
    provided_key = (request.headers.get("X-ADMIN-KEY") or "").strip()

    if env == "production":
        if configured_key and provided_key == configured_key:
            return
        raise HTTPException(status_code=403, detail="Invalid or missing admin key.")

    if not provided_key:
        logger.warning("Admin endpoint accessed without X-ADMIN-KEY in development mode.")
    elif configured_key and provided_key != configured_key:
        logger.warning("Admin endpoint accessed with mismatched X-ADMIN-KEY in development mode.")


def create_app() -> FastAPI:
    app = FastAPI(
        title="PakGov Jobs Public API",
        version="0.1.0",
        description="Public search API for Pakistan government jobs with filter support.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=LOCAL_DEV_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            mode=settings.mode.value,
            time=datetime.now(timezone.utc),
        )

    @app.get(
        "/jobs/search",
        response_model=JobSearchResponse,
        tags=["jobs"],
        summary="Search jobs with filters",
    )
    def jobs_search(
        q: str | None = Query(default=None, description="Keyword query for job text/title."),
        city: str | None = Query(default=None, description="City filter (contains match)."),
        ministry: str | None = Query(default=None, description="Ministry/department filter."),
        source_type: str | None = Query(default=None, description="Source type exact match."),
        min_experience: int | None = Query(default=None, ge=0, description="Minimum years of experience."),
        max_experience: int | None = Query(default=None, ge=0, description="Maximum years of experience."),
        education: str | None = Query(default=None, description="Education text contains filter."),
        deadline_from: date | None = Query(default=None, description="Deadline start date (YYYY-MM-DD)."),
        deadline_to: date | None = Query(default=None, description="Deadline end date (YYYY-MM-DD)."),
        include_expired: bool = Query(default=False, description="Include expired jobs in results."),
        include_minimal: bool = Query(default=True, description="Include basic minimal listings in results."),
        page: int = Query(default=1, ge=1, description="1-based result page."),
        page_size: int = Query(default=20, ge=1, le=50, description="Results per page (max 50)."),
        sort: SortOption = Query(default="newest", description="Sort order."),
    ) -> JobSearchResponse:
        """
        Search jobs with keyword and structured filters.

        Example:
        `GET /jobs/search?q=assistant+director&city=Islamabad&page=1&page_size=20&sort=deadline_asc`
        """
        if min_experience is not None and max_experience is not None and min_experience > max_experience:
            raise HTTPException(status_code=422, detail="min_experience cannot be greater than max_experience")

        if deadline_from is not None and deadline_to is not None and deadline_from > deadline_to:
            raise HTTPException(status_code=422, detail="deadline_from cannot be after deadline_to")

        filters = JobSearchFilters(
            q=q,
            city=city,
            ministry=ministry,
            source_type=source_type,
            min_experience=min_experience,
            max_experience=max_experience,
            education=education,
            deadline_from=deadline_from,
            deadline_to=deadline_to,
            include_expired=include_expired,
            include_minimal=include_minimal,
            page=page,
            page_size=page_size,
            sort=sort,
        )

        try:
            return search_jobs(filters)
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/search request")
            raise HTTPException(status_code=500, detail="Job search failed unexpectedly")

    @app.get(
        "/jobs/facets/cities",
        response_model=CityFacetResponse,
        tags=["jobs"],
        summary="Get city facets",
    )
    def jobs_facets_cities() -> CityFacetResponse:
        try:
            return get_city_facets()
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/facets/cities request")
            raise HTTPException(status_code=500, detail="City facets lookup failed unexpectedly")

    @app.get(
        "/jobs/facets/ministries",
        response_model=MinistryFacetResponse,
        tags=["jobs"],
        summary="Get ministry facets",
    )
    def jobs_facets_ministries() -> MinistryFacetResponse:
        try:
            return get_ministry_facets()
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/facets/ministries request")
            raise HTTPException(status_code=500, detail="Ministry facets lookup failed unexpectedly")

    @app.get(
        "/jobs/facets/source-types",
        response_model=SourceTypeFacetResponse,
        tags=["jobs"],
        summary="Get source type facets",
    )
    def jobs_facets_source_types() -> SourceTypeFacetResponse:
        try:
            return get_source_type_facets()
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/facets/source-types request")
            raise HTTPException(status_code=500, detail="Source type facets lookup failed unexpectedly")

    @app.get(
        "/jobs/stats",
        response_model=JobStatsResponse,
        tags=["jobs"],
        summary="Get overall jobs stats",
    )
    def jobs_stats() -> JobStatsResponse:
        try:
            return get_job_stats()
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/stats request")
            raise HTTPException(status_code=500, detail="Jobs stats lookup failed unexpectedly")

    @app.get(
        "/jobs/{canonical_id}",
        response_model=CanonicalJobGroupResponse,
        tags=["jobs"],
        summary="Get all source rows for a canonical job group",
    )
    def jobs_by_canonical(
        canonical_id: str,
        limit: int = Query(default=500, ge=1, le=500, description="Maximum rows returned."),
    ) -> CanonicalJobGroupResponse:
        try:
            rows, total = get_jobs_by_canonical_id(canonical_id=canonical_id, limit=limit)
        except SupabaseNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Unexpected error during /jobs/%s request", canonical_id)
            raise HTTPException(status_code=500, detail="Canonical job lookup failed unexpectedly")

        return CanonicalJobGroupResponse(
            canonical_id=canonical_id,
            total=total,
            results=rows,
        )

    @app.post(
        "/saved-searches",
        response_model=SavedSearchItem,
        tags=["saved-searches"],
        summary="Create saved search",
    )
    def saved_searches_create(
        payload: SavedSearchCreateRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> SavedSearchItem:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name cannot be empty")

        try:
            row = create_saved_search(
                user_id=current_user.user_id,
                name=name,
                query_json=payload.filters,
                user_email=current_user.email,
            )
            return SavedSearchItem.model_validate(row)
        except HTTPException:
            raise
        except Exception:
            logger.exception("Unexpected error during POST /saved-searches")
            raise HTTPException(status_code=500, detail="Saved search creation failed unexpectedly")

    @app.get(
        "/saved-searches",
        response_model=SavedSearchListResponse,
        tags=["saved-searches"],
        summary="List saved searches for current user",
    )
    def saved_searches_list(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> SavedSearchListResponse:
        try:
            rows = list_saved_searches(user_id=current_user.user_id)
            return SavedSearchListResponse(results=[SavedSearchItem.model_validate(row) for row in rows])
        except HTTPException:
            raise
        except Exception:
            logger.exception("Unexpected error during GET /saved-searches")
            raise HTTPException(status_code=500, detail="Saved searches listing failed unexpectedly")

    @app.patch(
        "/saved-searches/{saved_search_id}",
        response_model=SavedSearchItem,
        tags=["saved-searches"],
        summary="Update one saved search for current user",
    )
    def saved_searches_update(
        saved_search_id: str,
        payload: SavedSearchUpdateRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> SavedSearchItem:
        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            raise HTTPException(status_code=422, detail="At least one field must be provided")

        if "name" in updates:
            trimmed = str(updates["name"]).strip()
            if not trimmed:
                raise HTTPException(status_code=422, detail="name cannot be empty")
            updates["name"] = trimmed

        if "notify_email" in updates:
            value = updates["notify_email"]
            if value is None:
                updates["notify_email"] = None
            else:
                trimmed_email = str(value).strip()
                updates["notify_email"] = trimmed_email or None

        if "frequency" in updates:
            updates["frequency"] = str(updates["frequency"]).strip().lower()

        try:
            row = update_saved_search(
                user_id=current_user.user_id,
                saved_search_id=saved_search_id,
                updates=updates,
            )
            if row is None:
                raise HTTPException(status_code=404, detail="Saved search not found")
            return SavedSearchItem.model_validate(row)
        except HTTPException:
            raise
        except Exception:
            logger.exception("Unexpected error during PATCH /saved-searches/%s", saved_search_id)
            raise HTTPException(status_code=500, detail="Saved search update failed unexpectedly")

    @app.delete(
        "/saved-searches/{saved_search_id}",
        response_model=SavedSearchDeleteResponse,
        tags=["saved-searches"],
        summary="Delete one saved search for current user",
    )
    def saved_searches_delete(
        saved_search_id: str,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> SavedSearchDeleteResponse:
        try:
            deleted = delete_saved_search(user_id=current_user.user_id, saved_search_id=saved_search_id)
            if not deleted:
                raise HTTPException(status_code=404, detail="Saved search not found")
            return SavedSearchDeleteResponse(deleted=True)
        except HTTPException:
            raise
        except Exception:
            logger.exception("Unexpected error during DELETE /saved-searches/%s", saved_search_id)
            raise HTTPException(status_code=500, detail="Saved search delete failed unexpectedly")

    @app.get(
        "/admin/queue",
        tags=["admin"],
        summary="Queue status counts",
    )
    def admin_queue_status(request: Request) -> dict[str, int]:
        _require_admin_access(request)
        counts = get_queue_status_counts()
        return {
            "pending": int(counts.get("pending", 0)),
            "processing": int(counts.get("processing", 0)),
            "done": int(counts.get("done", 0)),
            "failed": int(counts.get("failed", 0)),
            "dead": int(counts.get("dead", 0)),
        }

    @app.get(
        "/admin/crawl-errors",
        tags=["admin"],
        summary="Recent crawl errors log lines",
    )
    def admin_crawl_errors(
        request: Request,
        lines: int = Query(default=100, ge=1, le=2000, description="How many recent lines to return."),
    ) -> dict[str, object]:
        _require_admin_access(request)
        if not CRAWL_ERRORS_LOG_PATH.exists():
            return {"count": 0, "lines": []}

        with CRAWL_ERRORS_LOG_PATH.open("r", encoding="utf-8", errors="replace") as handle:
            recent_lines = [line.rstrip("\n") for line in deque(handle, maxlen=lines)]
        return {"count": len(recent_lines), "lines": recent_lines}

    @app.get(
        "/admin/alerts/last-run",
        tags=["admin"],
        summary="Latest alerts runner summary",
    )
    def admin_alerts_last_run(request: Request) -> dict[str, object]:
        _require_admin_access(request)
        if not ALERTS_LAST_RUN_PATH.exists():
            raise HTTPException(status_code=404, detail="alerts_last_run.json not found")

        try:
            payload = json.loads(ALERTS_LAST_RUN_PATH.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read alerts last-run payload")
            raise HTTPException(status_code=500, detail="Failed to read alerts last-run payload")

        if not isinstance(payload, dict):
            raise HTTPException(status_code=500, detail="alerts_last_run payload is invalid")
        return payload

    @app.post(
        "/admin/ingest/run",
        tags=["admin"],
        summary="Trigger ingestion run in the background",
    )
    def admin_ingest_run(
        request: Request,
        profile: str = Query(default="hourly_fast", description="hourly_fast|daily_full|admin_manual"),
        claim_limit: int | None = Query(default=None, ge=1, le=5000),
        dry_run: bool = Query(default=False),
        extract_now: bool = Query(default=False, description="Enable inline extraction (admin_manual only)."),
    ) -> dict[str, object]:
        _require_admin_access(request)

        normalized_profile = str(profile or "hourly_fast").strip().lower()
        allowed_profiles = {"hourly_fast", "daily_full", "admin_manual"}
        if normalized_profile not in allowed_profiles:
            raise HTTPException(status_code=422, detail="profile must be hourly_fast, daily_full, or admin_manual")

        run_id = f"ingest-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
        started_at = datetime.now(timezone.utc).isoformat()
        log_path = PROJECT_ROOT / "logs" / f"{run_id}.log"
        cmd = ["bash", "scripts/run_ingest.sh", "--profile", normalized_profile]
        if claim_limit is not None:
            cmd.extend(["--claim-limit", str(int(claim_limit))])
        if dry_run:
            cmd.append("--dry-run")
        if extract_now and normalized_profile == "admin_manual":
            cmd.append("--extract-now")

        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as handle:
                subprocess.Popen(  # noqa: S603
                    cmd,
                    cwd=str(PROJECT_ROOT),
                    stdout=handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except Exception:
            logger.exception("Failed to spawn ingest background run")
            raise HTTPException(status_code=500, detail="Failed to start ingest run")

        return {
            "run_id": run_id,
            "started_at": started_at,
            "profile": normalized_profile,
            "dry_run": bool(dry_run),
            "extract_now": bool(extract_now and normalized_profile == "admin_manual"),
            "claim_limit": claim_limit,
            "log_path": str(log_path),
        }

    @app.get(
        "/admin/ingest/status",
        tags=["admin"],
        summary="Get last ingest run status payload",
    )
    def admin_ingest_status(request: Request) -> dict[str, object]:
        _require_admin_access(request)
        if not INGEST_LAST_RUN_PATH.exists():
            return {"available": False, "status": "never"}

        try:
            payload = json.loads(INGEST_LAST_RUN_PATH.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read ingest last-run payload")
            raise HTTPException(status_code=500, detail="Failed to read ingest last-run payload")

        if not isinstance(payload, dict):
            raise HTTPException(status_code=500, detail="ingest_last_run payload is invalid")
        payload = dict(payload)
        payload["available"] = True
        return payload

    @app.get(
        "/admin/sources/health",
        tags=["admin"],
        summary="Source health summary for the last 24 hours",
    )
    def admin_sources_health(request: Request) -> dict[str, object]:
        _require_admin_access(request)
        rows = list_source_health(window_hours=24)
        return {
            "window_hours": 24,
            "count": len(rows),
            "sources": rows,
        }

    @app.get(
        "/admin/sources/{source_id}/runs",
        tags=["admin"],
        summary="Recent run history for one source",
    )
    def admin_source_runs(
        request: Request,
        source_id: str,
        limit: int = Query(default=20, ge=1, le=200, description="Max rows to return."),
    ) -> dict[str, object]:
        _require_admin_access(request)
        rows = list_source_runs(source_id=source_id, limit=limit)
        return {
            "source_id": source_id,
            "count": len(rows),
            "runs": rows,
        }

    return app


app = create_app()
