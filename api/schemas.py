from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SortOption = Literal["deadline_asc", "deadline_desc", "newest"]
SavedSearchFrequency = Literal["instant", "daily"]


class HealthResponse(BaseModel):
    status: str = Field(examples=["ok"])
    mode: str = Field(examples=["db-only"])
    time: datetime = Field(examples=["2026-02-13T14:30:00+00:00"])


class JobSearchFilters(BaseModel):
    q: str | None = Field(default=None, examples=["assistant director"])
    city: str | None = Field(default=None, examples=["Islamabad"])
    ministry: str | None = Field(default=None, examples=["Ministry of Finance"])
    source_type: str | None = Field(default=None, examples=["official_website"])
    min_experience: int | None = Field(default=None, ge=0, examples=[2])
    max_experience: int | None = Field(default=None, ge=0, examples=[8])
    education: str | None = Field(default=None, examples=["Bachelor"])
    deadline_from: date | None = Field(default=None, examples=["2026-02-01"])
    deadline_to: date | None = Field(default=None, examples=["2026-04-30"])
    include_expired: bool = Field(default=False, examples=[False])
    include_minimal: bool = Field(default=True, examples=[True])
    page: int = Field(default=1, ge=1, examples=[1])
    page_size: int = Field(default=20, ge=1, le=50, examples=[20])
    sort: SortOption = Field(default="newest", examples=["deadline_asc"])


class JobSearchResultItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = Field(default=None, examples=["Assistant Director (IT)"])
    ministry_department: str | None = Field(default=None, examples=["Ministry of IT"])
    bps_scale: str | None = Field(default=None, examples=["BPS-17"])
    city: str | None = Field(default=None, examples=["Lahore"])
    deadline: date | None = Field(default=None, examples=["2026-03-31"])
    education_required: str | None = Field(default=None, examples=["BS Computer Science"])
    experience_years: int | None = Field(default=None, examples=[3])
    source_link: str = Field(examples=["https://example.gov.pk/jobs/123"])
    source_type: str = Field(examples=["official_website"])
    raw_text: str | None = Field(default=None, examples=["Detailed job description..."])
    language: str | None = Field(default="en", examples=["en"])
    status: str = Field(default="unknown", examples=["active"])
    is_minimal: bool = Field(default=False, examples=[True])
    canonical_id: str | None = Field(default=None, examples=["61ea5af2-f2ea-4d66-9a8a-fdd19e885d13"])
    duplicate_count: int | None = Field(default=None, ge=1, examples=[3])
    extraction_error: bool = Field(default=False, examples=[False])
    raw_source: str | None = Field(default=None, examples=["https://example.gov.pk/notice.pdf"])
    created_at: datetime | None = Field(default=None, examples=["2026-02-13T12:00:00+00:00"])
    updated_at: datetime | None = Field(default=None, examples=["2026-02-13T12:00:00+00:00"])


class JobSearchResponse(BaseModel):
    page: int = Field(ge=1, examples=[1])
    page_size: int = Field(ge=1, le=50, examples=[20])
    total: int = Field(ge=0, examples=[123])
    results: list[JobSearchResultItem] = Field(default_factory=list)


class CanonicalJobGroupResponse(BaseModel):
    canonical_id: str = Field(examples=["61ea5af2-f2ea-4d66-9a8a-fdd19e885d13"])
    total: int = Field(ge=0, examples=[2])
    results: list[JobSearchResultItem] = Field(default_factory=list)


class CityFacetItem(BaseModel):
    city: str = Field(examples=["Islamabad"])
    count: int = Field(ge=0, examples=[42])


class CityFacetResponse(BaseModel):
    results: list[CityFacetItem] = Field(default_factory=list)


class MinistryFacetItem(BaseModel):
    ministry_department: str = Field(examples=["Ministry of IT"])
    count: int = Field(ge=0, examples=[28])


class MinistryFacetResponse(BaseModel):
    results: list[MinistryFacetItem] = Field(default_factory=list)


class SourceTypeFacetItem(BaseModel):
    source_type: str = Field(examples=["official_website"])
    count: int = Field(ge=0, examples=[91])


class SourceTypeFacetResponse(BaseModel):
    results: list[SourceTypeFacetItem] = Field(default_factory=list)


class JobStatsResponse(BaseModel):
    total_jobs: int = Field(ge=0, examples=[1203])
    active_jobs: int = Field(ge=0, examples=[587])
    expired_jobs: int = Field(ge=0, examples=[211])
    unknown_jobs: int = Field(ge=0, examples=[405])
    expiring_in_7_days: int = Field(ge=0, examples=[44])


class SavedSearchCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200, examples=["IT roles in Islamabad"])
    filters: dict = Field(
        default_factory=dict,
        examples=[
            {
                "q": "assistant director",
                "city": "Islamabad",
                "source_type": "official_website",
                "min_experience": 2,
                "max_experience": 5,
                "sort": "newest",
                "page_size": 20,
            }
        ],
    )


class SavedSearchItem(BaseModel):
    id: str = Field(examples=["1f4d95e3-6a3b-4e95-8f5d-0603d6bf9c65"])
    user_id: str = Field(examples=["8c2d41d5-f40f-4f2a-a779-c4ec4375ac39"])
    name: str = Field(examples=["IT roles in Islamabad"])
    query_json: dict = Field(default_factory=dict)
    notify_enabled: bool = Field(default=True, examples=[True])
    notify_email: str | None = Field(default=None, examples=["alerts@example.com"])
    frequency: SavedSearchFrequency = Field(default="instant", examples=["instant"])
    last_notified_at: datetime | None = Field(default=None, examples=["2026-02-13T12:00:00+00:00"])
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SavedSearchListResponse(BaseModel):
    results: list[SavedSearchItem] = Field(default_factory=list)


class SavedSearchDeleteResponse(BaseModel):
    deleted: bool = Field(examples=[True])


class SavedSearchUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200, examples=["Updated search name"])
    notify_enabled: bool | None = Field(default=None, examples=[True])
    notify_email: str | None = Field(default=None, examples=["alerts@example.com"])
    frequency: SavedSearchFrequency | None = Field(default=None, examples=["daily"])
