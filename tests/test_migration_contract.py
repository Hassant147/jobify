import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.migrations import _base_statements


def test_migration_sql_contract_contains_required_columns_and_constraints() -> None:
    sql = "\n".join(_base_statements(768)).lower()

    assert "extraction_error" in sql
    assert "is_minimal boolean" in sql
    assert "minimal_reason text" in sql
    assert "raw_source" in sql
    assert "llm_processed_at timestamptz" in sql
    assert "status text not null default 'unknown'" in sql
    assert "expired_at timestamptz" in sql
    assert "last_seen_at timestamptz" in sql
    assert "job_fingerprint text" in sql
    assert "canonical_id uuid" in sql
    assert "source_link text not null unique" in sql or "unique on public.jobs(source_link)" in sql
    assert "check (source_type in ('official_website', 'newspaper_image', 'aggregator'))" in sql
    assert "check (status in ('active', 'expired', 'unknown'))" in sql
    assert "idx_jobs_status" in sql
    assert "idx_jobs_deadline" in sql
    assert "idx_jobs_last_seen_at" in sql
    assert "idx_jobs_job_fingerprint" in sql
    assert "idx_jobs_canonical_id" in sql
    assert "idx_jobs_raw_text_fts" in sql
    assert "to_tsvector('simple', coalesce(raw_text, ''))" in sql
    assert "create table if not exists public.canonical_jobs" in sql
    assert "upsert_canonical_job" in sql
    assert "create table if not exists public.artifacts" in sql
    assert "unique index if not exists idx_artifacts_source_link_content_hash_unique" in sql
    assert "idx_artifacts_source_id_fetched_at" in sql
    assert "idx_artifacts_extracted_fetched_at" in sql
    assert "idx_artifacts_raw_text_fts" in sql
    assert "create table if not exists public.source_runs" in sql
    assert "idx_source_runs_source_id_started_at" in sql
    assert "create or replace function public.search_jobs" in sql
    assert "websearch_to_tsquery('simple', v_q)" in sql
    assert "p_created_after timestamptz default null" in sql
    assert "p_include_expired boolean default false" in sql
    assert "p_include_minimal boolean default true" in sql
    assert "duplicate_count bigint" in sql
    assert "total_count" in sql
    assert "create extension if not exists pgcrypto" in sql
    assert "create table if not exists public.saved_searches" in sql
    assert "notify_enabled boolean default true" in sql
    assert "notify_email text" in sql
    assert "frequency text not null default 'instant'" in sql
    assert "last_notified_at timestamptz" in sql
    assert "saved_searches_frequency_check" in sql
    assert "create table if not exists public.search_alert_state" in sql
    assert "idx_saved_searches_user_id" in sql
    assert "idx_saved_searches_alert_scan" in sql
    assert "idx_search_alert_state_saved_search_id" in sql
    assert "create or replace function public.jobs_facets_cities" in sql
    assert "create or replace function public.jobs_facets_ministries" in sql
    assert "create or replace function public.jobs_facets_source_types" in sql
    assert "create or replace function public.jobs_stats" in sql
    assert "expired_jobs bigint" in sql
    assert "unknown_jobs bigint" in sql
