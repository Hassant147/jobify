from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from core.models import ContentType, JobCandidate, SourceType
from database.store_artifact import list_unextracted_artifacts, update_artifact_extraction_state
from database.store_job import store_job_with_result
from processor.ai_processor import AIProcessor
from processor.llm_client import GroqBudgetHardCapExceeded, GroqBudgetSoftCapExceeded
from runner.source_registry import SourceRegistryError, load_source_registry


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Process unextracted artifacts into normalized jobs.")
    parser.add_argument("--limit", type=int, default=50, help="Maximum artifacts to process (default: 50).")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be processed without DB writes.")
    return parser.parse_args(argv)


def _source_type_lookup() -> dict[str, SourceType]:
    try:
        entries = load_source_registry()
    except SourceRegistryError:
        return {}
    return {entry.id: entry.source_type for entry in entries}


def _candidate_from_artifact(artifact: dict, source_type_map: dict[str, SourceType]) -> JobCandidate:
    source_link = str(artifact.get("source_link") or "").strip()
    source_id = str(artifact.get("source_id") or "").strip()
    content_type_raw = str(artifact.get("content_type") or "text").strip().lower()
    source_type = source_type_map.get(source_id, SourceType.AGGREGATOR)

    if content_type_raw == "image":
        media_url = str(artifact.get("media_url") or source_link).strip()
        return JobCandidate(
            source_link=source_link,
            source_type=source_type,
            content_type=ContentType.IMAGE,
            media_url=media_url,
            image_urls=[media_url] if media_url else None,
            raw_source=f"artifact:{artifact.get('id')}",
        )

    if content_type_raw == "pdf":
        media_url = str(artifact.get("media_url") or source_link).strip()
        return JobCandidate(
            source_link=source_link,
            source_type=source_type,
            content_type=ContentType.PDF,
            media_url=media_url,
            raw_source=f"artifact:{artifact.get('id')}",
        )

    text_value = artifact.get("raw_text")
    return JobCandidate(
        source_link=source_link,
        source_type=source_type,
        content_type=ContentType.TEXT,
        raw_text=str(text_value or ""),
        raw_source=f"artifact:{artifact.get('id')}",
    )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    if args.limit <= 0:
        print("--limit must be greater than 0.", file=sys.stderr)
        return 2

    logger = get_logger("extractor.run_extract")
    logger.info(
        "Starting extractor worker | has_db=%s | has_ai=%s | limit=%s | dry_run=%s",
        settings.has_db,
        settings.has_ai,
        args.limit,
        bool(args.dry_run),
    )

    if not settings.has_db:
        logger.error("DB is not configured; extractor requires DB access.")
        return 1

    artifacts = list_unextracted_artifacts(limit=args.limit)
    if not artifacts:
        logger.info("No unextracted artifacts found")
        return 0

    source_type_map = _source_type_lookup()
    ai_processor = AIProcessor(propagate_budget_exceptions=True)

    processed = 0
    stored = 0
    extraction_errors = 0
    skipped_budget = 0

    for artifact in artifacts:
        artifact_id = str(artifact.get("id") or "").strip()
        source_link = str(artifact.get("source_link") or "").strip()
        if not artifact_id or not source_link:
            continue

        if args.dry_run:
            logger.info(
                "DRY-RUN artifact | id=%s | source_id=%s | source_link=%s | content_type=%s",
                artifact_id,
                artifact.get("source_id"),
                source_link,
                artifact.get("content_type"),
            )
            processed += 1
            continue

        try:
            candidate = _candidate_from_artifact(artifact, source_type_map)
            record = ai_processor.process_candidate(candidate)
            record = record.model_copy(
                update={
                    "content_hash": artifact.get("content_hash"),
                    "llm_processed_at": datetime.now(timezone.utc).isoformat() if settings.has_ai else None,
                    "last_seen_at": datetime.now(timezone.utc).isoformat(),
                }
            )

            store_result = store_job_with_result(record)
            processed += 1
            if not store_result["success"]:
                extraction_errors += 1
                update_artifact_extraction_state(
                    artifact_id,
                    extracted=False,
                    extraction_error=True,
                    extraction_error_reason="store_job_failed",
                    llm_model=ai_processor.model_name if settings.has_ai else None,
                )
                continue

            stored += 1
            update_artifact_extraction_state(
                artifact_id,
                extracted=True,
                extraction_error=bool(record.extraction_error),
                extraction_error_reason="ai_fallback" if record.extraction_error else None,
                llm_model=ai_processor.model_name if settings.has_ai else None,
            )
        except GroqBudgetSoftCapExceeded:
            skipped_budget += 1
            logger.warning("Groq soft cap reached; stopping extraction loop")
            break
        except GroqBudgetHardCapExceeded:
            skipped_budget += 1
            logger.warning("Groq hard cap reached; stopping extraction loop")
            break
        except Exception as exc:
            extraction_errors += 1
            logger.exception("Artifact extraction failed | artifact_id=%s | source_link=%s", artifact_id, source_link)
            update_artifact_extraction_state(
                artifact_id,
                extracted=True,
                extraction_error=True,
                extraction_error_reason=str(exc)[:500],
                llm_model=ai_processor.model_name if settings.has_ai else None,
            )

    logger.info(
        "Extractor complete | fetched=%s | processed=%s | stored=%s | extraction_errors=%s | budget_stops=%s | dry_run=%s",
        len(artifacts),
        processed,
        stored,
        extraction_errors,
        skipped_budget,
        bool(args.dry_run),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
