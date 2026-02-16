from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from core.models import ContentType, JobCandidate, JobRecord, SourceType
from crawlers.base import BaseCrawler
from database.store_artifact import (
    compute_artifact_hash,
    infer_base_domain,
    store_artifact,
)
from database.source_runs import store_source_run
from database.store_job import (
    get_existing_job_state,
    store_job_with_result,
    store_minimal_job,
    touch_job_timestamps,
)
from processor.ai_processor import AIProcessor
from processor.minimal_job import build_minimal_job_from_artifact
from processor.text_cleaner import clean_html_to_text
from runner.persistent_queue import (
    QueueItem,
    claim_batch,
    clear_queue,
    enqueue,
    get_queue_status_counts,
    mark_done,
    mark_failed,
    release,
    recover_stale_processing,
)
from runner.source_registry import (
    SourceRegistryEntry,
    SourceRegistryError,
    load_source_registry,
    select_sources_for_profile,
)

DEFAULT_CLAIM_LIMIT = 10
MAX_CLAIM_LIMIT = 5000
DEFAULT_INGEST_PROFILE = "daily_full"
INGEST_PROFILE_CHOICES = ("hourly_fast", "daily_full", "admin_manual")
INGEST_LAST_RUN_PATH = PROJECT_ROOT / "data" / "ingest_last_run.json"
GROQ_USAGE_PATH = PROJECT_ROOT / "data" / "groq_usage.json"


class _DetailFetcher(BaseCrawler):
    source_name = "detail_fetch"

    def crawl(self) -> list[JobCandidate]:
        return []


def _load_module_from_path(file_path: Path):
    module_name = f"crawlers.{file_path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module from {file_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover_crawlers() -> list[type[BaseCrawler]]:
    logger = get_logger("runner")
    crawlers_path = PROJECT_ROOT / "crawlers"
    discovered: list[type[BaseCrawler]] = []

    for file_path in sorted(crawlers_path.glob("*.py")):
        if file_path.stem == "base":
            continue

        try:
            module = _load_module_from_path(file_path)
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if issubclass(obj, BaseCrawler) and obj is not BaseCrawler:
                    discovered.append(obj)
        except Exception:
            logger.exception("Failed to load crawler module: %s", file_path)

    logger.info("Discovered %s crawler(s)", len(discovered))
    return discovered


def _crawler_module_name(crawler_cls: type[BaseCrawler]) -> str:
    return crawler_cls.__module__.split(".")[-1]


def select_crawlers_from_registry(
    discovered: list[type[BaseCrawler]],
    registry_sources: list[SourceRegistryEntry],
) -> tuple[list[type[BaseCrawler]], dict[str, SourceRegistryEntry]]:
    """Resolve crawler classes from enabled registry entries, preserving registry order."""
    logger = get_logger("runner")
    module_map: dict[str, type[BaseCrawler]] = {}
    for crawler_cls in discovered:
        module_map[_crawler_module_name(crawler_cls)] = crawler_cls

    selected: list[type[BaseCrawler]] = []
    source_by_crawler: dict[str, SourceRegistryEntry] = {}
    for source in registry_sources:
        if not source.enabled:
            continue

        requested_module = source.crawler_module.split(".")[-1]
        crawler_cls = module_map.get(requested_module)
        if crawler_cls is None:
            logger.warning(
                "Enabled source has no matching crawler module; skipping | id=%s | module=%s",
                source.id,
                source.crawler_module,
            )
            continue

        selected.append(crawler_cls)
        source_by_crawler.setdefault(crawler_cls.__name__, source)

    return selected, source_by_crawler


def build_crawler_run_plan(
    discovered: list[type[BaseCrawler]],
    registry_sources: list[SourceRegistryEntry],
) -> list[tuple[type[BaseCrawler], SourceRegistryEntry]]:
    """Build an ordered (crawler class, source entry) run plan from enabled registry entries."""
    logger = get_logger("runner")
    module_map: dict[str, type[BaseCrawler]] = {}
    for crawler_cls in discovered:
        module_map[_crawler_module_name(crawler_cls)] = crawler_cls

    plan: list[tuple[type[BaseCrawler], SourceRegistryEntry]] = []
    for source in registry_sources:
        if not source.enabled:
            continue
        requested_module = source.crawler_module.split(".")[-1]
        crawler_cls = module_map.get(requested_module)
        if crawler_cls is None:
            logger.warning(
                "Enabled source has no matching crawler module; skipping | id=%s | module=%s",
                source.id,
                source.crawler_module,
            )
            continue
        plan.append((crawler_cls, source))

    return plan


def _instantiate_crawler(crawler_cls: type[BaseCrawler], source: SourceRegistryEntry | None) -> BaseCrawler:
    if source is None:
        return crawler_cls()

    for kwargs in ({"source_entry": source}, {"source": source}):
        try:
            instance = crawler_cls(**kwargs)
            if isinstance(instance, BaseCrawler):
                return instance
        except TypeError:
            continue

    try:
        instance = crawler_cls(source)
        if isinstance(instance, BaseCrawler):
            return instance
    except TypeError:
        pass

    return crawler_cls()


def _apply_politeness_overrides(crawler: BaseCrawler, source: SourceRegistryEntry) -> None:
    if source.verify_ssl is not None:
        crawler.verify_ssl = source.verify_ssl
    if source.max_candidates is not None:
        crawler.max_candidates = source.max_candidates

    if source.politeness is None:
        return

    if source.politeness.crawl_delay_seconds is not None:
        crawler.base_delay_seconds = source.politeness.crawl_delay_seconds
    if source.politeness.crawl_jitter_ratio is not None:
        crawler.jitter_ratio = source.politeness.crawl_jitter_ratio
    if source.politeness.http_timeout_seconds is not None:
        crawler.timeout_seconds = source.politeness.http_timeout_seconds
    if source.politeness.http_max_retries is not None:
        crawler.max_retries = source.politeness.http_max_retries


def run_crawler(crawler_cls: type[BaseCrawler], source: SourceRegistryEntry | None = None) -> dict[str, Any]:
    logger = get_logger("runner")
    crawler_name = crawler_cls.__name__

    try:
        crawler = _instantiate_crawler(crawler_cls, source)
        if source is not None:
            _apply_politeness_overrides(crawler, source)
        crawled = crawler.crawl() or []

        candidates: list[JobCandidate] = []
        for item in crawled:
            try:
                candidate = item if isinstance(item, JobCandidate) else JobCandidate.model_validate(item)
                candidates.append(candidate)
            except Exception:
                logger.exception("Invalid candidate dropped | crawler=%s", crawler_name)

        logger.info("Crawler completed | crawler=%s | candidates=%s", crawler_name, len(candidates))
        return {
            "crawler": crawler_name,
            "status": "ok",
            "candidates": candidates,
            "job_candidates": len(candidates),
            "error": None,
        }
    except Exception as exc:
        logger.exception("Crawler failed | crawler=%s", crawler_name)
        return {
            "crawler": crawler_name,
            "status": "failed",
            "candidates": [],
            "job_candidates": 0,
            "error": str(exc),
        }


def _fallback_record(candidate: JobCandidate) -> JobRecord:
    return JobRecord.minimal_from_candidate(candidate, extraction_error=True)


def _content_hash_from_text(value: str | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _queue_item_to_candidate(
    item: QueueItem,
    source_by_id: dict[str, SourceRegistryEntry],
) -> JobCandidate:
    source = source_by_id.get(item.source_id)
    source_type = source.source_type if source is not None else SourceType.AGGREGATOR
    title_hint = source.name if source is not None else "Queued Source"
    raw_text = f"Queued source link: {item.source_link}"
    inferred_content_type = _infer_content_type_from_source(item.source_link, source)

    if inferred_content_type in {ContentType.IMAGE, ContentType.PDF}:
        media_source_type = SourceType.NEWSPAPER_IMAGE if _is_newspaper_source(source) else source_type
        provenance = (
            f"source={source.name if source is not None else item.source_id} | media_url={item.source_link}"
        )
        return JobCandidate(
            source_link=item.source_link,
            source_type=media_source_type,
            content_type=inferred_content_type,
            raw_text=raw_text,
            media_url=item.source_link,
            image_urls=[item.source_link] if inferred_content_type == ContentType.IMAGE else None,
            title_hint=title_hint,
            ministry_hint=source.name if source is not None else None,
            raw_source=provenance,
            provenance=provenance,
        )

    return JobCandidate(
        source_link=item.source_link,
        source_type=source_type,
        content_type=ContentType.TEXT,
        raw_text=raw_text,
        title_hint=title_hint,
        ministry_hint=source.name if source is not None else None,
    )


def _is_newspaper_source(source: SourceRegistryEntry | None) -> bool:
    if source is None:
        return False
    return (source.kind or "").lower() == "newspaper_ads" or bool(source.requires_ocr)


def _infer_content_type_from_source(
    source_link: str,
    source: SourceRegistryEntry | None,
) -> ContentType:
    lowered = (source_link or "").lower().split("?", 1)[0]
    if lowered.endswith(".pdf"):
        return ContentType.PDF
    if lowered.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff")):
        return ContentType.IMAGE
    if _is_newspaper_source(source):
        return ContentType.IMAGE
    return ContentType.TEXT


def _build_detail_candidate(
    item: QueueItem,
    source_by_id: dict[str, SourceRegistryEntry],
    listing_candidate: JobCandidate | None,
    detail_fetcher: BaseCrawler,
    logger,
) -> tuple[JobCandidate | None, int | None, str | None]:
    source = source_by_id.get(item.source_id)
    source_type = (
        source.source_type
        if source is not None
        else (listing_candidate.source_type if listing_candidate is not None else SourceType.AGGREGATOR)
    )

    if source is not None:
        _apply_politeness_overrides(detail_fetcher, source)

    response = detail_fetcher.fetch(item.source_link)
    if response is None:
        reason = "detail fetch failed"
        logger.warning("Detail fetch failed | source_link=%s", item.source_link)
        return None, None, reason

    raw_html = response.text or ""
    cleaned_text = clean_html_to_text(raw_html)
    if not cleaned_text:
        reason = "detail fetch returned empty cleaned text"
        logger.warning("Detail fetch returned empty cleaned text | source_link=%s", item.source_link)
        return None, response.status_code, reason

    title_hint = (
        listing_candidate.title_hint
        if listing_candidate is not None and listing_candidate.title_hint
        else (source.name if source is not None else "Queued Source")
    )
    ministry_hint = (
        listing_candidate.ministry_hint
        if listing_candidate is not None and listing_candidate.ministry_hint
        else (source.name if source is not None else None)
    )
    language_hint = listing_candidate.language_hint if listing_candidate is not None else None

    return (
        JobCandidate(
            source_link=item.source_link,
            source_type=source_type,
            content_type=ContentType.TEXT,
            raw_text=cleaned_text,
            title_hint=title_hint,
            ministry_hint=ministry_hint,
            language_hint=language_hint,
            raw_source="detail_fetch",
        ),
        response.status_code,
        None,
    )


def _artifact_content_type_value(candidate: JobCandidate, fetched_text: bool) -> str:
    if candidate.content_type == ContentType.IMAGE:
        return "image"
    if candidate.content_type == ContentType.PDF:
        return "pdf"
    if fetched_text:
        return "html"
    return "text"


def _artifact_payload_from_queue_item(
    item: QueueItem,
    source_by_id: dict[str, SourceRegistryEntry],
    listing_candidate: JobCandidate | None,
    detail_fetcher: BaseCrawler,
    logger,
) -> tuple[dict[str, Any], JobCandidate | None]:
    queued_candidate = listing_candidate or _queue_item_to_candidate(item, source_by_id)
    source_link = queued_candidate.source_link
    base_domain = infer_base_domain(source_link)

    if queued_candidate.content_type in {ContentType.IMAGE, ContentType.PDF}:
        media_url = queued_candidate.media_url or source_link
        content_hash = compute_artifact_hash(raw_text=None, raw_bytes=None)
        artifact_payload: dict[str, Any] = {
            "source_link": source_link,
            "source_id": item.source_id,
            "base_domain": base_domain,
            "content_type": _artifact_content_type_value(queued_candidate, fetched_text=False),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "content_hash": content_hash,
            "raw_text": None,
            "media_url": media_url,
            "http_status": None,
            "fetch_error": None,
        }
        return artifact_payload, queued_candidate

    detail_candidate, http_status, fetch_error = _build_detail_candidate(
        item,
        source_by_id,
        queued_candidate,
        detail_fetcher,
        logger,
    )
    cleaned_text = detail_candidate.raw_text if detail_candidate is not None else None
    content_hash = compute_artifact_hash(raw_text=cleaned_text, raw_bytes=None)
    artifact_payload = {
        "source_link": source_link,
        "source_id": item.source_id,
        "base_domain": base_domain,
        "content_type": _artifact_content_type_value(queued_candidate, fetched_text=True),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "content_hash": content_hash,
        "raw_text": cleaned_text,
        "media_url": None,
        "http_status": http_status,
        "fetch_error": fetch_error,
    }
    return artifact_payload, detail_candidate


def _mark_queue_done(item: QueueItem, logger, reason: str) -> None:
    mark_done(item.id)
    logger.info(
        "Queue item marked done | source_id=%s | source_link=%s | reason=%s",
        item.source_id,
        item.source_link,
        reason,
    )


def _mark_queue_failed(item: QueueItem, logger, reason: str) -> None:
    mark_failed(item.id, reason)
    logger.warning(
        "Queue item marked failed | source_id=%s | source_link=%s | reason=%s",
        item.source_id,
        item.source_link,
        reason,
    )


def _is_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _maybe_reset_queue_on_start(logger) -> int:
    reset_requested = _is_truthy(os.getenv("QUEUE_RESET_ON_START", "false"))
    if not reset_requested:
        return 0

    environment = (os.getenv("ENV", "development") or "development").strip().lower()
    if environment == "production":
        logger.warning("QUEUE_RESET_ON_START=true refused because ENV=production")
        return 0

    removed = clear_queue()
    logger.warning(
        "QUEUE_RESET_ON_START=true applied; queue table cleared | removed=%s | env=%s",
        removed,
        environment,
    )
    return removed


def _resolve_claim_limit(cli_claim_limit: int | None) -> int:
    if cli_claim_limit is not None:
        return max(1, min(MAX_CLAIM_LIMIT, int(cli_claim_limit)))

    env_value = (os.getenv("INGEST_CLAIM_LIMIT") or "").strip()
    if env_value:
        try:
            return max(1, min(MAX_CLAIM_LIMIT, int(env_value)))
        except ValueError:
            pass

    return DEFAULT_CLAIM_LIMIT


def _resolve_collector_max_detail_fetch_per_run() -> int:
    configured = getattr(settings, "collector_max_detail_fetch_per_run", MAX_CLAIM_LIMIT)
    try:
        numeric = int(configured)
    except (TypeError, ValueError):
        numeric = MAX_CLAIM_LIMIT
    return max(1, min(MAX_CLAIM_LIMIT, numeric))


def _read_groq_requests_used_today() -> int:
    try:
        payload = json.loads(GROQ_USAGE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        return max(0, int(payload.get("request_count") or 0))
    except (TypeError, ValueError):
        return 0


def _write_ingest_last_run(metrics: dict[str, Any], logger) -> None:
    INGEST_LAST_RUN_PATH.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(metrics, indent=2, ensure_ascii=True) + "\n"
    tmp_path = INGEST_LAST_RUN_PATH.with_suffix(".tmp")
    try:
        tmp_path.write_text(rendered, encoding="utf-8")
        tmp_path.replace(INGEST_LAST_RUN_PATH)
    except Exception:
        logger.exception("Failed to write ingest last-run metrics")


def _sample_error(errors_sample: list[str], message: str) -> None:
    if len(errors_sample) >= 5:
        return
    text = str(message or "").strip()
    if not text:
        return
    errors_sample.append(text[:400])


def _claim_queue_batch(limit: int, claim_status: str, logger) -> list[QueueItem]:
    normalized = (claim_status or "pending").strip().lower()
    if normalized == "pending":
        return claim_batch(limit=limit)

    logger.warning(
        "Unsupported --claim-status value; no queue items claimed | claim_status=%s",
        normalized,
    )
    return []


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one ingestion cycle (crawl -> queue -> artifact collection -> optional inline extraction)."
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=DEFAULT_INGEST_PROFILE,
        choices=INGEST_PROFILE_CHOICES,
        help=f"Ingestion profile ({', '.join(INGEST_PROFILE_CHOICES)}).",
    )
    parser.add_argument(
        "--claim-limit",
        type=int,
        default=None,
        help=f"Max claimed queue items for processing stage (default {DEFAULT_CLAIM_LIMIT}).",
    )
    parser.add_argument(
        "--skip-enqueue",
        "--process-only",
        action="store_true",
        dest="skip_enqueue",
        help="Skip Stage A crawler enqueue and run processing-only Stage B.",
    )
    parser.add_argument(
        "--claim-status",
        type=str,
        default="pending",
        help="Queue status to claim for processing (default: pending).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run profile selection only and write ingest run metrics without queue/DB mutation.",
    )
    parser.add_argument(
        "--extract-now",
        action="store_true",
        help="Run AI extraction inline after artifact persistence (default: disabled).",
    )
    parser.add_argument(
        "--collector-only",
        "--no-ai",
        action="store_true",
        dest="collector_only",
        help="Collector-only mode: persist artifacts + minimal jobs, never invoke AI/OCR extraction.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else [])
    if args.claim_limit is not None and args.claim_limit <= 0:
        print("--claim-limit must be greater than 0.", file=sys.stderr)
        return 2
    if not str(args.claim_status or "").strip():
        print("--claim-status must not be empty.", file=sys.stderr)
        return 2

    logger = get_logger("runner")
    run_start_time = datetime.now(timezone.utc).isoformat()
    run_id = f"run-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
    claim_limit = _resolve_claim_limit(args.claim_limit)
    collector_max_per_run = _resolve_collector_max_detail_fetch_per_run()
    effective_claim_limit = min(claim_limit, collector_max_per_run)
    collector_only = bool(args.collector_only)
    profile = str(args.profile or DEFAULT_INGEST_PROFILE).strip().lower() or DEFAULT_INGEST_PROFILE

    logger.info(
        "Starting crawler runner | mode=%s | has_db=%s | has_ai=%s | profile=%s | claim_limit=%s | effective_claim_limit=%s | collector_max_per_run=%s | skip_enqueue=%s | claim_status=%s | dry_run=%s | extract_now=%s | collector_only=%s",
        settings.mode.value,
        settings.has_db,
        settings.has_ai,
        profile,
        claim_limit,
        effective_claim_limit,
        collector_max_per_run,
        bool(args.skip_enqueue),
        str(args.claim_status).strip().lower(),
        bool(args.dry_run),
        bool(args.extract_now),
        collector_only,
    )

    status = "ok"
    exit_code = 0
    errors_sample: list[str] = []

    sources_selected_count = 0
    profile_rule = "fallback_discovery_mode"
    discovered_crawlers: list[type[BaseCrawler]] = []
    crawler_classes: list[type[BaseCrawler]] = []
    run_plan: list[tuple[type[BaseCrawler], SourceRegistryEntry]] = []
    source_by_crawler_name: dict[str, SourceRegistryEntry] = {}
    source_by_id: dict[str, SourceRegistryEntry] = {}

    results: list[dict[str, Any]] = []
    batch: list[QueueItem] = []
    processed_candidates = 0
    queued_inserted = 0
    queued_skipped = 0
    skipped_candidates = 0
    stored_candidates = 0
    artifacts_inserted = 0
    artifacts_updated = 0
    artifacts_skipped = 0
    minimal_jobs_inserted = 0
    minimal_jobs_updated = 0
    failed_candidates = 0
    db_inserted = 0
    db_updated = 0
    db_unknown = 0
    candidate_lookup: dict[tuple[str, str], JobCandidate] = {}
    source_run_stats: dict[str, dict[str, Any]] = {}
    extract_now_enabled = bool(args.extract_now)

    def _source_stat_entry(source_id: str) -> dict[str, Any]:
        normalized_source_id = str(source_id or "").strip()
        if normalized_source_id not in source_run_stats:
            source_run_stats[normalized_source_id] = {
                "source_id": normalized_source_id,
                "run_id": run_id,
                "started_at": run_start_time,
                "finished_at": None,
                "status": "ok",
                "discovered_links": 0,
                "artifacts_inserted": 0,
                "artifacts_skipped": 0,
                "items_failed": 0,
                "error_sample": None,
            }
        return source_run_stats[normalized_source_id]

    def _mark_source_failure(source_id: str, message: str) -> None:
        entry = _source_stat_entry(source_id)
        entry["status"] = "failed"
        if not entry.get("error_sample"):
            text = str(message or "").strip()
            entry["error_sample"] = text[:500] if text else None

    try:
        discovered_crawlers = discover_crawlers()
        crawler_classes = discovered_crawlers

        try:
            registry_sources = load_source_registry()
            selected_sources, profile_meta = select_sources_for_profile(registry_sources, profile=profile)
            profile_rule = str(profile_meta.get("rule") or "enabled_only")
            sources_selected_count = len(selected_sources)
            preview_ids = [source.id for source in selected_sources[:10]]
            logger.info(
                "PROFILE_SELECTION | profile=%s | selected_count=%s | ids=%s | rule=%s | matched_profiles=%s | matched_priority=%s",
                profile,
                len(selected_sources),
                preview_ids,
                profile_rule,
                int(profile_meta.get("matched_profiles") or 0),
                int(profile_meta.get("matched_priority") or 0),
            )
            run_plan = build_crawler_run_plan(discovered_crawlers, selected_sources)
            crawler_classes = [crawler_cls for crawler_cls, _source in run_plan]
            source_by_crawler_name = {}
            for crawler_cls, source in run_plan:
                source_by_crawler_name.setdefault(crawler_cls.__name__, source)
            source_by_id = {source.id: source for source in registry_sources}
            logger.info(
                "Loaded source registry | total=%s | enabled=%s | selected_for_profile=%s | run_plan=%s",
                len(registry_sources),
                len([item for item in registry_sources if item.enabled]),
                len(selected_sources),
                len(run_plan),
            )
        except SourceRegistryError as exc:
            sources_selected_count = len(discovered_crawlers)
            profile_rule = "fallback_discovery_mode"
            logger.warning("Source registry unavailable; falling back to discovery mode | reason=%s", exc)

        if not crawler_classes and not args.skip_enqueue and not args.dry_run:
            logger.warning("No crawler classes selected for this run")
            exit_code = 0
            return exit_code
        if not crawler_classes and (args.skip_enqueue or args.dry_run):
            logger.info("No crawler classes selected; continuing because Stage A is skipped or dry-run is enabled.")

        if args.dry_run:
            logger.info(
                "Dry-run complete | profile=%s | selected_sources=%s | no_enqueue_or_processing=true",
                profile,
                sources_selected_count,
            )
            exit_code = 0
            return exit_code

        extract_now_enabled = bool(args.extract_now)
        if collector_only and extract_now_enabled:
            logger.warning("--extract-now ignored because collector-only mode is enabled")
            extract_now_enabled = False

        ai_processor: AIProcessor | None = None
        if extract_now_enabled and not collector_only:
            if settings.has_ai:
                ai_processor = AIProcessor()
                logger.info("Inline extraction enabled")
            else:
                logger.warning("GROQ_API_KEY missing; inline extraction will use fallback records")
        else:
            logger.info(
                "Inline extraction disabled%s; run extractor worker for Stage B enrichment",
                " (collector-only mode)" if collector_only else "",
            )

        if not settings.has_db:
            logger.warning("No DB credentials available; storage will be skipped")

        detail_fetcher: BaseCrawler = _DetailFetcher()

        _maybe_reset_queue_on_start(logger)

        recovered = recover_stale_processing(max_age_minutes=30)
        if recovered:
            logger.info("Recovered stale processing queue items | count=%s", recovered)

        # Stage A: run enabled crawlers and enqueue discovered links.
        if args.skip_enqueue:
            logger.info("Stage A skipped (--skip-enqueue/--process-only); using queued items only.")
        else:
            if run_plan:
                stage_a_plan: list[tuple[type[BaseCrawler], SourceRegistryEntry | None]] = [
                    (crawler_cls, source) for crawler_cls, source in run_plan
                ]
            else:
                stage_a_plan = [
                    (crawler_cls, source_by_crawler_name.get(crawler_cls.__name__)) for crawler_cls in crawler_classes
                ]

            for crawler_cls, source in stage_a_plan:
                source_id = source.id if source is not None else crawler_cls.__name__.lower()
                source_started_at = datetime.now(timezone.utc).isoformat()
                crawler_result = run_crawler(crawler_cls, source=source)
                source_finished_at = datetime.now(timezone.utc).isoformat()
                results.append(crawler_result)
                source_entry = _source_stat_entry(source_id)
                source_entry["started_at"] = source_started_at
                source_entry["finished_at"] = source_finished_at
                if str(crawler_result.get("status") or "") == "failed":
                    _mark_source_failure(
                        source_id,
                        f"crawler={crawler_cls.__name__} error={str(crawler_result.get('error') or 'unknown')}",
                    )
                    _sample_error(
                        errors_sample,
                        f"crawler={crawler_cls.__name__} error={str(crawler_result.get('error') or 'unknown')}",
                    )

                candidates: list[JobCandidate] = crawler_result.get("candidates", [])
                source_entry["discovered_links"] += len(candidates)
                if not candidates:
                    continue

                links = [candidate.source_link for candidate in candidates]
                inserted, skipped = enqueue(source_id=source_id, links=links)
                queued_inserted += inserted
                queued_skipped += skipped

                for candidate in candidates:
                    candidate_lookup[(source_id, candidate.source_link)] = candidate

            logger.info(
                "Queue enqueue complete | inserted=%s | skipped=%s | known_candidates=%s",
                queued_inserted,
                queued_skipped,
                len(candidate_lookup),
            )

        # Stage B: claim queue batch, collect raw artifacts, optionally run inline extraction.
        if not settings.has_db:
            logger.warning("DB missing: skipping processing; leaving queue pending.")
        else:
            normalized_claim_status = str(args.claim_status).strip().lower()
            if effective_claim_limit < claim_limit:
                logger.info(
                    "Collector cap applied | claim_limit=%s | collector_max_per_run=%s | effective_claim_limit=%s",
                    claim_limit,
                    collector_max_per_run,
                    effective_claim_limit,
                )
            batch = _claim_queue_batch(limit=effective_claim_limit, claim_status=normalized_claim_status, logger=logger)
            logger.info("Queue claim complete | claim_status=%s | claimed=%s", normalized_claim_status, len(batch))

        for item in batch:
            source_entry = _source_stat_entry(item.source_id)
            source_entry["finished_at"] = datetime.now(timezone.utc).isoformat()
            listing_candidate = candidate_lookup.get((item.source_id, item.source_link))
            try:
                artifact_payload, detail_candidate = _artifact_payload_from_queue_item(
                    item,
                    source_by_id,
                    listing_candidate,
                    detail_fetcher,
                    logger,
                )
            except Exception as exc:
                logger.exception("Artifact collection failed | id=%s | source_link=%s", item.id, item.source_link)
                _mark_queue_failed(item, logger, str(exc))
                failed_candidates += 1
                source_entry["items_failed"] += 1
                _mark_source_failure(item.source_id, str(exc))
                _sample_error(errors_sample, str(exc))
                continue

            artifact_store_status = store_artifact(artifact_payload)
            if artifact_store_status is None:
                failed_candidates += 1
                reason = "artifact persistence failed"
                _mark_queue_failed(item, logger, reason)
                source_entry["items_failed"] += 1
                _mark_source_failure(item.source_id, reason)
                _sample_error(errors_sample, reason)
                continue

            if artifact_store_status == "inserted":
                artifacts_inserted += 1
                source_entry["artifacts_inserted"] += 1
            elif artifact_store_status == "updated":
                artifacts_updated += 1
                source_entry["artifacts_skipped"] += 1
            else:
                artifacts_skipped += 1
                source_entry["artifacts_skipped"] += 1

            if collector_only:
                source = source_by_id.get(item.source_id)
                minimal_artifact_payload = dict(artifact_payload)
                minimal_artifact_payload["title_hint"] = (
                    detail_candidate.title_hint
                    if detail_candidate is not None and detail_candidate.title_hint
                    else (listing_candidate.title_hint if listing_candidate is not None else None)
                )
                minimal_artifact_payload["ministry_hint"] = (
                    detail_candidate.ministry_hint
                    if detail_candidate is not None and detail_candidate.ministry_hint
                    else (listing_candidate.ministry_hint if listing_candidate is not None else None)
                )
                minimal_artifact_payload["language_hint"] = (
                    detail_candidate.language_hint
                    if detail_candidate is not None and detail_candidate.language_hint
                    else (listing_candidate.language_hint if listing_candidate is not None else None)
                )
                if source is not None:
                    minimal_artifact_payload["source_name"] = source.name
                    minimal_artifact_payload["registry_kind"] = source.kind
                    minimal_artifact_payload["registry_category"] = source.category
                    minimal_artifact_payload["source_type"] = source.source_type.value
                elif listing_candidate is not None:
                    minimal_artifact_payload["source_type"] = listing_candidate.source_type.value

                try:
                    minimal_record = build_minimal_job_from_artifact(minimal_artifact_payload)
                    store_result = store_minimal_job(minimal_record)
                except Exception as exc:
                    logger.exception("Minimal job persistence failed | source_link=%s", item.source_link)
                    failed_candidates += 1
                    reason = f"minimal job persistence failed: {exc}"
                    _mark_queue_failed(item, logger, reason)
                    source_entry["items_failed"] += 1
                    _mark_source_failure(item.source_id, reason)
                    _sample_error(errors_sample, reason)
                    continue

                if not bool(store_result.get("success")):
                    failed_candidates += 1
                    reason = "minimal job persistence failed"
                    _mark_queue_failed(item, logger, reason)
                    source_entry["items_failed"] += 1
                    _mark_source_failure(item.source_id, reason)
                    _sample_error(errors_sample, reason)
                    continue

                stored_candidates += 1
                inserted = store_result.get("inserted")
                if inserted is True:
                    minimal_jobs_inserted += 1
                    db_inserted += 1
                elif inserted is False:
                    minimal_jobs_updated += 1
                    db_updated += 1
                else:
                    minimal_jobs_updated += 1
                    db_unknown += 1

                _mark_queue_done(
                    item,
                    logger,
                    f"artifact+minimal persisted ({artifact_store_status}, inserted={inserted})",
                )
                continue

            _mark_queue_done(item, logger, f"artifact persisted ({artifact_store_status})")

            if not extract_now_enabled:
                continue

            if detail_candidate is None:
                skipped_candidates += 1
                continue

            content_hash_value = artifact_payload.get("content_hash") or _content_hash_from_text(detail_candidate.raw_text)
            content_hash = str(content_hash_value) if content_hash_value else None
            existing_state = get_existing_job_state(detail_candidate.source_link)
            if content_hash and existing_state is not None and existing_state.content_hash == content_hash:
                touched = touch_job_timestamps(detail_candidate.source_link)
                if touched:
                    skipped_candidates += 1
                else:
                    failed_candidates += 1
                    source_entry["items_failed"] += 1
                    _mark_source_failure(item.source_id, "unchanged content but timestamp touch failed")
                    _sample_error(errors_sample, "unchanged content but timestamp touch failed")
                continue

            try:
                if ai_processor is not None:
                    record = ai_processor.process_candidate(detail_candidate)
                else:
                    record = _fallback_record(detail_candidate)
                record = record.model_copy(
                    update={
                        "content_hash": content_hash or None,
                        "llm_processed_at": datetime.now(timezone.utc).isoformat() if ai_processor else None,
                        "last_seen_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                processed_candidates += 1
            except Exception:
                logger.exception("Candidate processing failed | source_link=%s", detail_candidate.source_link)
                failed_candidates += 1
                source_entry["items_failed"] += 1
                _mark_source_failure(item.source_id, "candidate processing failed")
                _sample_error(errors_sample, "candidate processing failed")
                continue

            try:
                store_result = store_job_with_result(record)
                if store_result["success"]:
                    stored_candidates += 1
                    backend = str(store_result.get("backend") or "")
                    inserted = store_result.get("inserted")
                    if backend == "postgres":
                        if inserted is True:
                            db_inserted += 1
                        elif inserted is False:
                            db_updated += 1
                        else:
                            db_unknown += 1
                    else:
                        db_unknown += 1
                else:
                    failed_candidates += 1
                    source_entry["items_failed"] += 1
                    _mark_source_failure(item.source_id, "store_job returned False (extract_now)")
                    _sample_error(errors_sample, "store_job returned False (extract_now)")
            except Exception:
                logger.exception("store_job failed | source_link=%s", record.source_link)
                failed_candidates += 1
                source_entry["items_failed"] += 1
                _mark_source_failure(item.source_id, "store_job exception (extract_now)")
                _sample_error(errors_sample, "store_job exception (extract_now)")

        all_counts = get_queue_status_counts()
        delta_counts = get_queue_status_counts(since_first_seen=run_start_time)
        logger.info(
            "Queue status counts | all=%s | run_delta_since=%s | delta=%s",
            all_counts,
            run_start_time,
            delta_counts,
        )

        failures = [item for item in results if item["status"] == "failed"]
        logger.info(
            "Runner complete | profile=%s | crawlers=%s | crawler_failures=%s | queued_inserted=%s | queued_skipped=%s | claimed=%s | artifacts_inserted=%s | artifacts_updated=%s | artifacts_skipped=%s | minimal_jobs_inserted=%s | minimal_jobs_updated=%s | processed_candidates=%s | stored=%s | db_inserted=%s | db_updated=%s | db_unknown=%s | candidate_failures=%s | extract_now=%s | collector_only=%s",
            profile,
            len(results),
            len(failures),
            queued_inserted,
            queued_skipped,
            len(batch),
            artifacts_inserted,
            artifacts_updated,
            artifacts_skipped,
            minimal_jobs_inserted,
            minimal_jobs_updated,
            processed_candidates,
            stored_candidates,
            db_inserted,
            db_updated,
            db_unknown,
            failed_candidates,
            bool(extract_now_enabled),
            collector_only,
        )
        exit_code = 0
    except Exception as exc:
        status = "failed"
        _sample_error(errors_sample, str(exc))
        logger.exception("Runner encountered an unexpected top-level failure")
        exit_code = 1
    finally:
        finished_at = datetime.now(timezone.utc).isoformat()
        crawler_failures = len([item for item in results if item.get("status") == "failed"])
        metrics = {
            "run_id": run_id,
            "started_at": run_start_time,
            "finished_at": finished_at,
            "status": status if exit_code == 0 else "failed",
            "profile": profile,
            "claim_limit": claim_limit,
            "claim_limit_effective": effective_claim_limit,
            "collector_max_detail_fetch_per_run": collector_max_per_run,
            "sources_selected": sources_selected_count,
            "sources_run": len(results),
            "profile_rule": profile_rule,
            "links_enqueued": queued_inserted,
            "claimed": len(batch),
            "artifacts_inserted": artifacts_inserted,
            "artifacts_updated": artifacts_updated,
            "artifacts_skipped": artifacts_skipped,
            "minimal_jobs_inserted": minimal_jobs_inserted,
            "minimal_jobs_updated": minimal_jobs_updated,
            "processed": processed_candidates,
            "inserted": db_inserted,
            "updated": db_updated,
            "skipped": queued_skipped + skipped_candidates,
            "failed": failed_candidates + crawler_failures,
            "groq_requests_used_today": _read_groq_requests_used_today(),
            "errors_sample": errors_sample[:5],
            "dry_run": bool(args.dry_run),
            "extract_now": bool(extract_now_enabled),
            "collector_only": collector_only,
        }
        has_source_runs_backend = bool(
            getattr(settings, "has_postgres_url", False) or getattr(settings, "has_supabase_sdk", False)
        )
        if source_run_stats and has_source_runs_backend and not args.dry_run:
            for source_id, source_entry in sorted(source_run_stats.items()):
                payload = dict(source_entry)
                payload["run_id"] = run_id
                payload["started_at"] = payload.get("started_at") or run_start_time
                payload["finished_at"] = payload.get("finished_at") or finished_at
                try:
                    persisted = store_source_run(payload)
                    if not persisted:
                        logger.warning("source_runs write skipped | source_id=%s | run_id=%s", source_id, run_id)
                except Exception:
                    logger.exception("source_runs write failed | source_id=%s | run_id=%s", source_id, run_id)
        _write_ingest_last_run(metrics, logger)
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
