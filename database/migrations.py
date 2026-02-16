from __future__ import annotations

import sys
import time
from pathlib import Path

import psycopg

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import ConfigError, get_logger, settings


def _resolve_embedding_dim(embedding_dim: int | None) -> int:
    value = embedding_dim if embedding_dim is not None else settings.embedding_dim
    if value <= 0:
        raise ValueError("EMBEDDING_DIM must be a positive integer")
    return value


def _base_statements(embedding_dim: int) -> list[str]:
    return [
        "CREATE EXTENSION IF NOT EXISTS vector;",
        "CREATE EXTENSION IF NOT EXISTS pgcrypto;",
        """
        CREATE TABLE IF NOT EXISTS public.jobs (
            id BIGSERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            ministry_department TEXT,
            bps_scale TEXT,
            city TEXT,
            deadline DATE,
            education_required TEXT,
            experience_years INT,
            source_link TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL CHECK (source_type IN ('official_website', 'newspaper_image', 'aggregator')),
            raw_text TEXT,
            language TEXT DEFAULT 'en',
            embedding VECTOR(%d),
            content_hash TEXT,
            llm_processed_at TIMESTAMPTZ,
            last_seen_at TIMESTAMPTZ,
            status TEXT NOT NULL DEFAULT 'unknown'
                CHECK (status IN ('active', 'expired', 'unknown')),
            expired_at TIMESTAMPTZ,
            job_fingerprint TEXT,
            canonical_id UUID,
            extraction_error BOOLEAN DEFAULT FALSE,
            is_minimal BOOLEAN NOT NULL DEFAULT FALSE,
            minimal_reason TEXT,
            raw_source TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        """
        % embedding_dim,
        """
        CREATE TABLE IF NOT EXISTS public.canonical_jobs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            fingerprint TEXT NOT NULL UNIQUE,
            canonical_title TEXT,
            canonical_ministry TEXT,
            canonical_city TEXT,
            canonical_deadline DATE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """,
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS title TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS ministry_department TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS bps_scale TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS city TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS deadline DATE;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS education_required TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS experience_years INT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS source_link TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS source_type TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS raw_text TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS language TEXT DEFAULT 'en';",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS content_hash TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS llm_processed_at TIMESTAMPTZ;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS status TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS expired_at TIMESTAMPTZ;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS job_fingerprint TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS canonical_id UUID;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS extraction_error BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS is_minimal BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS minimal_reason TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS raw_source TEXT;",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ DEFAULT NOW();",
        "ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();",
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'jobs_canonical_id_fkey'
                AND conrelid = 'public.jobs'::regclass
            ) THEN
                ALTER TABLE public.jobs
                ADD CONSTRAINT jobs_canonical_id_fkey
                FOREIGN KEY (canonical_id)
                REFERENCES public.canonical_jobs(id);
            END IF;
        END
        $$;
        """,
        "UPDATE public.jobs SET last_seen_at = COALESCE(last_seen_at, updated_at, created_at, NOW()) WHERE last_seen_at IS NULL;",
        "UPDATE public.jobs SET status = 'unknown' WHERE status IS NULL OR BTRIM(status) = '';",
        "UPDATE public.jobs SET status = 'active' WHERE deadline IS NOT NULL AND deadline >= CURRENT_DATE;",
        "UPDATE public.jobs SET status = 'expired', expired_at = COALESCE(expired_at, NOW()) WHERE deadline IS NOT NULL AND deadline < CURRENT_DATE;",
        "UPDATE public.jobs SET status = 'unknown' WHERE deadline IS NULL;",
        "ALTER TABLE public.jobs ALTER COLUMN status SET DEFAULT 'unknown';",
        "ALTER TABLE public.jobs ALTER COLUMN status SET NOT NULL;",
        "UPDATE public.jobs SET is_minimal = FALSE WHERE is_minimal IS NULL;",
        "ALTER TABLE public.jobs ALTER COLUMN is_minimal SET DEFAULT FALSE;",
        "ALTER TABLE public.jobs ALTER COLUMN is_minimal SET NOT NULL;",
        "ALTER TABLE public.jobs ALTER COLUMN title SET NOT NULL;",
        "ALTER TABLE public.jobs ALTER COLUMN source_link SET NOT NULL;",
        "ALTER TABLE public.jobs ALTER COLUMN source_type SET NOT NULL;",
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'jobs_source_type_check'
                AND conrelid = 'public.jobs'::regclass
            ) THEN
                ALTER TABLE public.jobs
                ADD CONSTRAINT jobs_source_type_check
                CHECK (source_type IN ('official_website', 'newspaper_image', 'aggregator'));
            END IF;
        END
        $$;
        """,
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'jobs_status_check'
                AND conrelid = 'public.jobs'::regclass
            ) THEN
                ALTER TABLE public.jobs
                ADD CONSTRAINT jobs_status_check
                CHECK (status IN ('active', 'expired', 'unknown'));
            END IF;
        END
        $$;
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_source_link_unique ON public.jobs(source_link);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_status ON public.jobs(status);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_deadline ON public.jobs(deadline);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_last_seen_at ON public.jobs(last_seen_at);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_ministry_department ON public.jobs(ministry_department);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_city ON public.jobs(city);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_source_type ON public.jobs(source_type);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_is_minimal ON public.jobs(is_minimal);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_job_fingerprint ON public.jobs(job_fingerprint);",
        "CREATE INDEX IF NOT EXISTS idx_jobs_canonical_id ON public.jobs(canonical_id);",
        """
        CREATE OR REPLACE FUNCTION public.upsert_canonical_job(
            p_fingerprint TEXT,
            p_title TEXT DEFAULT NULL,
            p_ministry TEXT DEFAULT NULL,
            p_city TEXT DEFAULT NULL,
            p_deadline DATE DEFAULT NULL
        )
        RETURNS UUID
        LANGUAGE plpgsql
        AS $$
        DECLARE
            v_id UUID;
        BEGIN
            IF p_fingerprint IS NULL OR BTRIM(p_fingerprint) = '' THEN
                RETURN NULL;
            END IF;

            INSERT INTO public.canonical_jobs (
                fingerprint,
                canonical_title,
                canonical_ministry,
                canonical_city,
                canonical_deadline
            )
            VALUES (
                BTRIM(p_fingerprint),
                NULLIF(BTRIM(p_title), ''),
                NULLIF(BTRIM(p_ministry), ''),
                NULLIF(BTRIM(p_city), ''),
                p_deadline
            )
            ON CONFLICT (fingerprint) DO UPDATE
            SET
                canonical_title = COALESCE(public.canonical_jobs.canonical_title, EXCLUDED.canonical_title),
                canonical_ministry = COALESCE(public.canonical_jobs.canonical_ministry, EXCLUDED.canonical_ministry),
                canonical_city = COALESCE(public.canonical_jobs.canonical_city, EXCLUDED.canonical_city),
                canonical_deadline = COALESCE(public.canonical_jobs.canonical_deadline, EXCLUDED.canonical_deadline),
                updated_at = NOW()
            RETURNING id INTO v_id;

            RETURN v_id;
        END;
        $$;
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_jobs_raw_text_fts
        ON public.jobs USING GIN (to_tsvector('simple', COALESCE(raw_text, '')));
        """,
        """
        CREATE TABLE IF NOT EXISTS public.artifacts (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            source_link TEXT NOT NULL,
            source_id TEXT NOT NULL,
            base_domain TEXT NOT NULL,
            content_type TEXT NOT NULL
                CHECK (content_type IN ('text', 'html', 'pdf', 'image')),
            fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            content_hash TEXT NOT NULL,
            raw_text TEXT,
            media_url TEXT,
            storage_path TEXT,
            http_status INT,
            fetch_error TEXT,
            extracted BOOLEAN NOT NULL DEFAULT FALSE,
            extracted_at TIMESTAMPTZ,
            extraction_error BOOLEAN NOT NULL DEFAULT FALSE,
            extraction_error_reason TEXT,
            llm_model TEXT
        );
        """,
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS source_link TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS source_id TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS base_domain TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS content_type TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS fetched_at TIMESTAMPTZ DEFAULT NOW();",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS content_hash TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS raw_text TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS media_url TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS storage_path TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS http_status INT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS fetch_error TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS extracted BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS extracted_at TIMESTAMPTZ;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS extraction_error BOOLEAN DEFAULT FALSE;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS extraction_error_reason TEXT;",
        "ALTER TABLE public.artifacts ADD COLUMN IF NOT EXISTS llm_model TEXT;",
        "ALTER TABLE public.artifacts ALTER COLUMN source_link SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN source_id SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN base_domain SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN content_type SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN fetched_at SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN content_hash SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN extracted SET DEFAULT FALSE;",
        "UPDATE public.artifacts SET extracted = FALSE WHERE extracted IS NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN extracted SET NOT NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN extraction_error SET DEFAULT FALSE;",
        "UPDATE public.artifacts SET extraction_error = FALSE WHERE extraction_error IS NULL;",
        "ALTER TABLE public.artifacts ALTER COLUMN extraction_error SET NOT NULL;",
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'artifacts_content_type_check'
                AND conrelid = 'public.artifacts'::regclass
            ) THEN
                ALTER TABLE public.artifacts
                ADD CONSTRAINT artifacts_content_type_check
                CHECK (content_type IN ('text', 'html', 'pdf', 'image'));
            END IF;
        END
        $$;
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_artifacts_source_link_content_hash_unique ON public.artifacts(source_link, content_hash);",
        "CREATE INDEX IF NOT EXISTS idx_artifacts_source_id_fetched_at ON public.artifacts(source_id, fetched_at DESC);",
        "CREATE INDEX IF NOT EXISTS idx_artifacts_extracted_fetched_at ON public.artifacts(extracted, fetched_at);",
        """
        CREATE INDEX IF NOT EXISTS idx_artifacts_raw_text_fts
        ON public.artifacts USING GIN (to_tsvector('simple', COALESCE(raw_text, '')));
        """,
        """
        CREATE TABLE IF NOT EXISTS public.source_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            source_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ,
            status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
            discovered_links INT NOT NULL DEFAULT 0,
            artifacts_inserted INT NOT NULL DEFAULT 0,
            artifacts_skipped INT NOT NULL DEFAULT 0,
            items_failed INT NOT NULL DEFAULT 0,
            error_sample TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """,
        "CREATE INDEX IF NOT EXISTS idx_source_runs_source_id_started_at ON public.source_runs(source_id, started_at DESC);",
        "CREATE INDEX IF NOT EXISTS idx_source_runs_started_at ON public.source_runs(started_at DESC);",
        "CREATE INDEX IF NOT EXISTS idx_source_runs_run_id ON public.source_runs(run_id);",
        """
        CREATE TABLE IF NOT EXISTS public.saved_searches (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL,
            name TEXT NOT NULL,
            query_json JSONB NOT NULL,
            user_email TEXT,
            notify_enabled BOOLEAN DEFAULT TRUE,
            notify_email TEXT,
            frequency TEXT NOT NULL DEFAULT 'instant'
                CONSTRAINT saved_searches_frequency_check
                CHECK (frequency IN ('instant', 'daily')),
            last_notified_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        """,
        "ALTER TABLE public.saved_searches ADD COLUMN IF NOT EXISTS user_email TEXT;",
        "ALTER TABLE public.saved_searches ADD COLUMN IF NOT EXISTS notify_enabled BOOLEAN DEFAULT TRUE;",
        "ALTER TABLE public.saved_searches ADD COLUMN IF NOT EXISTS notify_email TEXT;",
        "ALTER TABLE public.saved_searches ADD COLUMN IF NOT EXISTS frequency TEXT DEFAULT 'instant';",
        "ALTER TABLE public.saved_searches ADD COLUMN IF NOT EXISTS last_notified_at TIMESTAMPTZ;",
        "UPDATE public.saved_searches SET notify_enabled = TRUE WHERE notify_enabled IS NULL;",
        """
        UPDATE public.saved_searches
        SET frequency = 'instant'
        WHERE
            frequency IS NULL
            OR BTRIM(frequency) = ''
            OR frequency NOT IN ('instant', 'daily');
        """,
        "ALTER TABLE public.saved_searches ALTER COLUMN notify_enabled SET DEFAULT TRUE;",
        "ALTER TABLE public.saved_searches ALTER COLUMN notify_enabled SET NOT NULL;",
        "ALTER TABLE public.saved_searches ALTER COLUMN frequency SET DEFAULT 'instant';",
        "ALTER TABLE public.saved_searches ALTER COLUMN frequency SET NOT NULL;",
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'saved_searches_frequency_check'
                AND conrelid = 'public.saved_searches'::regclass
            ) THEN
                ALTER TABLE public.saved_searches
                ADD CONSTRAINT saved_searches_frequency_check
                CHECK (frequency IN ('instant', 'daily'));
            END IF;
        END
        $$;
        """,
        """
        CREATE TABLE IF NOT EXISTS public.search_alert_state (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            saved_search_id UUID NOT NULL,
            last_checked_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ DEFAULT NOW(),
            updated_at TIMESTAMPTZ DEFAULT NOW()
        );
        """,
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'search_alert_state_saved_search_id_fkey'
                AND conrelid = 'public.search_alert_state'::regclass
            ) THEN
                ALTER TABLE public.search_alert_state
                ADD CONSTRAINT search_alert_state_saved_search_id_fkey
                FOREIGN KEY (saved_search_id)
                REFERENCES public.saved_searches(id)
                ON DELETE CASCADE;
            END IF;
        END
        $$;
        """,
        "CREATE INDEX IF NOT EXISTS idx_saved_searches_user_id ON public.saved_searches(user_id);",
        """
        CREATE INDEX IF NOT EXISTS idx_saved_searches_alert_scan
        ON public.saved_searches(notify_enabled, frequency, last_notified_at);
        """,
        """
        CREATE INDEX IF NOT EXISTS idx_saved_searches_notify_email
        ON public.saved_searches(notify_email)
        WHERE notify_email IS NOT NULL;
        """,
        "CREATE INDEX IF NOT EXISTS idx_search_alert_state_saved_search_id ON public.search_alert_state(saved_search_id);",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_search_alert_state_saved_search_id_unique ON public.search_alert_state(saved_search_id);",
        """
        DROP FUNCTION IF EXISTS public.search_jobs(
            TEXT,
            TEXT,
            TEXT,
            TEXT,
            INT,
            INT,
            TEXT,
            DATE,
            DATE,
            TIMESTAMPTZ,
            BOOLEAN,
            TEXT,
            INT,
            INT
        );
        """,
        """
        DROP FUNCTION IF EXISTS public.search_jobs(
            TEXT,
            TEXT,
            TEXT,
            TEXT,
            INT,
            INT,
            TEXT,
            DATE,
            DATE,
            TIMESTAMPTZ,
            BOOLEAN,
            BOOLEAN,
            TEXT,
            INT,
            INT
        );
        """,
        """
        CREATE OR REPLACE FUNCTION public.search_jobs(
            p_q TEXT DEFAULT NULL,
            p_city TEXT DEFAULT NULL,
            p_ministry TEXT DEFAULT NULL,
            p_source_type TEXT DEFAULT NULL,
            p_min_experience INT DEFAULT NULL,
            p_max_experience INT DEFAULT NULL,
            p_education TEXT DEFAULT NULL,
            p_deadline_from DATE DEFAULT NULL,
            p_deadline_to DATE DEFAULT NULL,
            p_created_after TIMESTAMPTZ DEFAULT NULL,
            p_include_expired BOOLEAN DEFAULT FALSE,
            p_include_minimal BOOLEAN DEFAULT TRUE,
            p_sort TEXT DEFAULT 'newest',
            p_page INT DEFAULT 1,
            p_page_size INT DEFAULT 20
        )
        RETURNS TABLE (
            id BIGINT,
            title TEXT,
            ministry_department TEXT,
            bps_scale TEXT,
            city TEXT,
            deadline DATE,
            education_required TEXT,
            experience_years INT,
            source_link TEXT,
            source_type TEXT,
            raw_text TEXT,
            language TEXT,
            status TEXT,
            is_minimal BOOLEAN,
            extraction_error BOOLEAN,
            raw_source TEXT,
            created_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ,
            canonical_id UUID,
            duplicate_count BIGINT,
            total_count BIGINT
        )
        LANGUAGE plpgsql
        STABLE
        AS $$
        DECLARE
            v_q TEXT := NULLIF(BTRIM(p_q), '');
            v_city TEXT := NULLIF(BTRIM(p_city), '');
            v_ministry TEXT := NULLIF(BTRIM(p_ministry), '');
            v_source_type TEXT := NULLIF(BTRIM(p_source_type), '');
            v_education TEXT := NULLIF(BTRIM(p_education), '');
            v_sort TEXT := LOWER(COALESCE(NULLIF(BTRIM(p_sort), ''), 'newest'));
            v_page INT := GREATEST(COALESCE(p_page, 1), 1);
            v_page_size INT := LEAST(GREATEST(COALESCE(p_page_size, 20), 1), 50);
        BEGIN
            RETURN QUERY
            WITH filtered AS (
                SELECT j.*
                FROM public.jobs AS j
                WHERE
                    (
                        v_q IS NULL
                        OR to_tsvector('simple', COALESCE(j.raw_text, ''))
                        @@ websearch_to_tsquery('simple', v_q)
                    )
                    AND (v_city IS NULL OR j.city ILIKE '%' || v_city || '%')
                    AND (v_ministry IS NULL OR j.ministry_department ILIKE '%' || v_ministry || '%')
                    AND (v_source_type IS NULL OR j.source_type = v_source_type)
                    AND (p_min_experience IS NULL OR j.experience_years >= p_min_experience)
                    AND (p_max_experience IS NULL OR j.experience_years <= p_max_experience)
                    AND (v_education IS NULL OR j.education_required ILIKE '%' || v_education || '%')
                    AND (p_deadline_from IS NULL OR j.deadline >= p_deadline_from)
                    AND (p_deadline_to IS NULL OR j.deadline <= p_deadline_to)
                    AND (p_created_after IS NULL OR j.created_at >= p_created_after)
                    AND (p_include_expired IS TRUE OR j.status IN ('active', 'unknown'))
                    AND (p_include_minimal IS TRUE OR COALESCE(j.is_minimal, FALSE) = FALSE)
            )
            SELECT
                f.id,
                f.title,
                f.ministry_department,
                f.bps_scale,
                f.city,
                f.deadline,
                f.education_required,
                f.experience_years,
                f.source_link,
                f.source_type,
                f.raw_text,
                f.language,
                f.status,
                f.is_minimal,
                f.extraction_error,
                f.raw_source,
                f.created_at,
                f.updated_at,
                f.canonical_id,
                CASE
                    WHEN f.canonical_id IS NULL THEN NULL
                    ELSE COUNT(*) OVER (PARTITION BY f.canonical_id)::BIGINT
                END AS duplicate_count,
                COUNT(*) OVER ()::BIGINT AS total_count
            FROM filtered AS f
            ORDER BY
                CASE WHEN v_sort = 'deadline_asc' THEN f.deadline END ASC NULLS LAST,
                CASE WHEN v_sort = 'deadline_desc' THEN f.deadline END DESC NULLS LAST,
                CASE WHEN v_sort NOT IN ('deadline_asc', 'deadline_desc') THEN f.created_at END DESC NULLS LAST,
                f.id DESC
            LIMIT v_page_size
            OFFSET (v_page - 1) * v_page_size;
        END;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.jobs_facets_cities()
        RETURNS TABLE (
            city TEXT,
            count BIGINT
        )
        LANGUAGE SQL
        STABLE
        AS $$
            SELECT
                BTRIM(j.city) AS city,
                COUNT(*)::BIGINT AS count
            FROM public.jobs AS j
            WHERE j.city IS NOT NULL AND BTRIM(j.city) <> ''
            GROUP BY BTRIM(j.city)
            ORDER BY count DESC, city ASC;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.jobs_facets_ministries()
        RETURNS TABLE (
            ministry_department TEXT,
            count BIGINT
        )
        LANGUAGE SQL
        STABLE
        AS $$
            SELECT
                BTRIM(j.ministry_department) AS ministry_department,
                COUNT(*)::BIGINT AS count
            FROM public.jobs AS j
            WHERE j.ministry_department IS NOT NULL AND BTRIM(j.ministry_department) <> ''
            GROUP BY BTRIM(j.ministry_department)
            ORDER BY count DESC, ministry_department ASC;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.jobs_facets_source_types()
        RETURNS TABLE (
            source_type TEXT,
            count BIGINT
        )
        LANGUAGE SQL
        STABLE
        AS $$
            SELECT
                j.source_type,
                COUNT(*)::BIGINT AS count
            FROM public.jobs AS j
            WHERE j.source_type IS NOT NULL
            GROUP BY j.source_type
            ORDER BY count DESC, source_type ASC;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.jobs_stats()
        RETURNS TABLE (
            total_jobs BIGINT,
            active_jobs BIGINT,
            expired_jobs BIGINT,
            unknown_jobs BIGINT,
            expiring_in_7_days BIGINT
        )
        LANGUAGE SQL
        STABLE
        AS $$
            SELECT
                COUNT(*)::BIGINT AS total_jobs,
                COUNT(*) FILTER (WHERE j.status = 'active')::BIGINT AS active_jobs,
                COUNT(*) FILTER (WHERE j.status = 'expired')::BIGINT AS expired_jobs,
                COUNT(*) FILTER (WHERE j.status = 'unknown')::BIGINT AS unknown_jobs,
                COUNT(*) FILTER (
                    WHERE
                        j.deadline IS NOT NULL
                        AND j.deadline >= CURRENT_DATE
                        AND j.deadline <= CURRENT_DATE + 7
                )::BIGINT AS expiring_in_7_days
            FROM public.jobs AS j;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.compute_job_status(p_deadline DATE)
        RETURNS TEXT
        LANGUAGE SQL
        STABLE
        AS $$
            SELECT
                CASE
                    WHEN p_deadline IS NULL THEN 'unknown'
                    WHEN p_deadline < CURRENT_DATE THEN 'expired'
                    ELSE 'active'
                END;
        $$;
        """,
        """
        CREATE OR REPLACE FUNCTION public.set_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = NOW();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """,
        "DROP TRIGGER IF EXISTS trg_jobs_set_updated_at ON public.jobs;",
        """
        CREATE TRIGGER trg_jobs_set_updated_at
        BEFORE UPDATE ON public.jobs
        FOR EACH ROW
        EXECUTE FUNCTION public.set_updated_at();
        """,
        "DROP TRIGGER IF EXISTS trg_canonical_jobs_set_updated_at ON public.canonical_jobs;",
        """
        CREATE TRIGGER trg_canonical_jobs_set_updated_at
        BEFORE UPDATE ON public.canonical_jobs
        FOR EACH ROW
        EXECUTE FUNCTION public.set_updated_at();
        """,
        "DROP TRIGGER IF EXISTS trg_saved_searches_set_updated_at ON public.saved_searches;",
        """
        CREATE TRIGGER trg_saved_searches_set_updated_at
        BEFORE UPDATE ON public.saved_searches
        FOR EACH ROW
        EXECUTE FUNCTION public.set_updated_at();
        """,
        "DROP TRIGGER IF EXISTS trg_search_alert_state_set_updated_at ON public.search_alert_state;",
        """
        CREATE TRIGGER trg_search_alert_state_set_updated_at
        BEFORE UPDATE ON public.search_alert_state
        FOR EACH ROW
        EXECUTE FUNCTION public.set_updated_at();
        """,
    ]


def _ensure_embedding_column(cur: psycopg.Cursor, embedding_dim: int, logger) -> None:
    try:
        cur.execute(f"ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS embedding VECTOR({embedding_dim});")
    except Exception:
        logger.exception(
            "Failed to ensure embedding column with VECTOR(%s). "
            "If an existing column has a different dimension, align EMBEDDING_DIM with deployed schema.",
            embedding_dim,
        )
        raise


def _create_vector_index(cur: psycopg.Cursor, logger) -> None:
    try:
        cur.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_embedding_ivfflat
            ON public.jobs USING ivfflat (embedding vector_cosine_ops)
            WITH (lists = 100);
            """
        )
        logger.info("Vector index created using ivfflat")
    except Exception:
        logger.exception("ivfflat index creation failed; trying hnsw")
        try:
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_embedding_hnsw
                ON public.jobs USING hnsw (embedding vector_cosine_ops);
                """
            )
            logger.info("Vector index created using hnsw")
        except Exception:
            logger.exception("hnsw index creation failed; continuing without vector index")


def _connect_with_retries(db_url: str, logger) -> psycopg.Connection:
    for attempt in range(settings.http_max_retries + 1):
        try:
            return psycopg.connect(db_url, connect_timeout=10, autocommit=True)
        except Exception:
            if attempt >= settings.http_max_retries:
                logger.exception("Database connection failed during migrations after retries")
                raise
            wait_seconds = 2 ** attempt
            logger.warning(
                "Migration DB connect retry | attempt=%s/%s | wait=%.2fs",
                attempt + 1,
                settings.http_max_retries,
                wait_seconds,
            )
            time.sleep(wait_seconds)

    raise RuntimeError("Migration DB connection retries exhausted")


def apply_migrations(db_url: str | None = None, embedding_dim: int | None = None) -> None:
    logger = get_logger("database.migrations")
    resolved_db_url = db_url or settings.supabase_db_url
    if not resolved_db_url:
        raise ConfigError(
            "SUPABASE_DB_URL is missing. Add SUPABASE_DB_URL to .env and rerun: "
            "`python database/migrations.py`."
        )

    resolved_embedding_dim = _resolve_embedding_dim(embedding_dim)
    logger.info("Applying migrations with EMBEDDING_DIM=%s", resolved_embedding_dim)

    with _connect_with_retries(resolved_db_url, logger) as conn:
        with conn.cursor() as cur:
            for statement in _base_statements(resolved_embedding_dim):
                cur.execute(statement)
            _ensure_embedding_column(cur, resolved_embedding_dim, logger)
            _create_vector_index(cur, logger)

    logger.info("Migrations applied successfully")


def main() -> int:
    logger = get_logger("database.migrations")
    try:
        apply_migrations()
        return 0
    except ConfigError as exc:
        logger.error("Migration run failed: %s", exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception:
        logger.exception("Migration run failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
