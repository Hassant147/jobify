from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.models import SourceType

GENERIC_CRAWLER_MODULE = "crawlers.generic_jobs_spider"


def _slug(value: str, max_len: int = 64) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not normalized:
        normalized = "source"
    return normalized[:max_len]


def _source_id_for_listing(listing_url: str, kind: str) -> str:
    parsed = urlparse(listing_url)
    domain = _slug(parsed.netloc)
    path = _slug(parsed.path or "root", max_len=40)
    digest = hashlib.sha1(listing_url.encode("utf-8")).hexdigest()[:8]
    return f"disc-{_slug(kind, max_len=20)}-{domain}-{path}-{digest}"


def _base_url(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/"


def _source_type_for_category(category: str) -> str:
    normalized = (category or "").strip().lower()
    if normalized == "aggregator":
        return SourceType.AGGREGATOR.value
    return SourceType.OFFICIAL_WEBSITE.value


def _normalize_registry_document(raw: dict[str, Any] | list[dict[str, Any]]) -> dict[str, Any]:
    if isinstance(raw, dict):
        sources = raw.get("sources", [])
        if not isinstance(sources, list):
            sources = []
        return {"sources": [item for item in sources if isinstance(item, dict)]}

    if isinstance(raw, list):
        return {"sources": [item for item in raw if isinstance(item, dict)]}

    return {"sources": []}


def _is_enabled_discovered(confidence_score: float, kind: str, threshold: float, notes: str) -> bool:
    if kind in {"tenders", "unknown"}:
        return False
    if "robots blocked" in notes.lower():
        return False
    return confidence_score >= threshold


def _merge_key(entry: dict[str, Any]) -> str:
    listing_url = str(entry.get("listing_url") or "").strip()
    base_url = str(entry.get("base_url") or "").strip()
    return listing_url or base_url


def _append_note(existing: str | None, extra: str | None) -> str | None:
    base = (existing or "").strip()
    addon = (extra or "").strip()
    if not addon:
        return base or None
    if not base:
        return addon
    if addon in base:
        return base
    return f"{base} | {addon}"


def _default_crawler_for_kind(kind: str) -> str:
    normalized = (kind or "").strip().lower()
    if normalized in {"careers_page", "jobs_portal", "psc_listings", "psc"}:
        return GENERIC_CRAWLER_MODULE
    return GENERIC_CRAWLER_MODULE


def _new_entry_from_candidate(candidate: dict[str, Any], threshold: float) -> dict[str, Any]:
    listing_url = str(candidate["listing_url"]).strip()
    confidence_score = float(candidate["confidence_score"])
    kind = str(candidate.get("kind") or "unknown")
    category = str(candidate.get("category") or "unknown")
    discovered_note = "Auto-discovered candidate source. Review before enabling widely."
    notes = _append_note(discovered_note, str(candidate.get("notes") or "").strip()) or discovered_note
    parsed = urlparse(listing_url)
    default_name = parsed.netloc or listing_url

    return {
        "id": _source_id_for_listing(listing_url, kind),
        "name": str(candidate.get("name") or default_name),
        "base_url": _base_url(listing_url),
        "listing_url": listing_url,
        "enabled": _is_enabled_discovered(
            confidence_score=confidence_score,
            kind=kind,
            threshold=threshold,
            notes=notes,
        ),
        "crawler_module": _default_crawler_for_kind(kind),
        "source_type": _source_type_for_category(category),
        "discovered": True,
        "confidence_score": round(confidence_score, 3),
        "category": category,
        "kind": kind,
        "seed_source": str(candidate.get("seed_source") or "discovery"),
        "max_candidates": 30,
        "verify_ssl": True,
        "notes": notes,
    }


def _find_existing_index(
    merged: list[dict[str, Any]],
    by_key: dict[str, int],
    new_entry: dict[str, Any],
) -> int | None:
    key = _merge_key(new_entry)
    if key and key in by_key:
        return by_key[key]

    target_domain = (new_entry.get("base_domain") or "").strip().lower()
    if not target_domain:
        target_domain = (urlparse(str(new_entry.get("listing_url") or "")).netloc or "").lower()

    for index, existing in enumerate(merged):
        existing_listing = str(existing.get("listing_url") or "").strip()
        existing_base = str(existing.get("base_url") or "").strip()
        existing_domain = (urlparse(existing_listing).netloc or urlparse(existing_base).netloc or "").lower()
        if existing_domain != target_domain:
            continue
        if not existing_listing:
            return index
    return None


def merge_registry_sources(
    existing_sources: list[dict[str, Any]],
    discovered_candidates: list[dict[str, Any]],
    threshold: float,
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = [dict(item) for item in existing_sources]
    by_key: dict[str, int] = {}
    for index, source in enumerate(merged):
        key = _merge_key(source)
        if key:
            by_key[key] = index

    for candidate in discovered_candidates:
        new_entry = _new_entry_from_candidate(candidate=candidate, threshold=threshold)
        existing_index = _find_existing_index(merged=merged, by_key=by_key, new_entry=new_entry)
        if existing_index is None:
            merged.append(new_entry)
            key = _merge_key(new_entry)
            if key:
                by_key[key] = len(merged) - 1
            continue

        existing = dict(merged[existing_index])
        existing_listing_url = str(existing.get("listing_url") or "").strip()
        existing_confidence = existing.get("confidence_score")
        existing_enabled = bool(existing.get("enabled", False))

        # Controlled merge: do not overwrite manual fields broadly.
        if not existing_listing_url:
            existing["listing_url"] = new_entry["listing_url"]
        if existing.get("confidence_score") is None:
            existing["confidence_score"] = new_entry["confidence_score"]
        else:
            try:
                if float(existing_confidence) < float(new_entry["confidence_score"]):
                    existing["confidence_score"] = new_entry["confidence_score"]
            except (TypeError, ValueError):
                existing["confidence_score"] = new_entry["confidence_score"]

        existing["discovered"] = True
        existing["category"] = new_entry["category"]
        existing["kind"] = new_entry["kind"]
        existing["seed_source"] = new_entry["seed_source"]
        existing["max_candidates"] = existing.get("max_candidates") or new_entry["max_candidates"]
        existing["verify_ssl"] = True if existing.get("verify_ssl") is None else bool(existing.get("verify_ssl"))
        if not str(existing.get("crawler_module") or "").strip():
            existing["crawler_module"] = _default_crawler_for_kind(str(new_entry["kind"]))
        existing["notes"] = _append_note(str(existing.get("notes") or "").strip(), str(new_entry.get("notes") or ""))
        if existing_enabled:
            existing["enabled"] = True
        elif existing.get("enabled") is None:
            existing["enabled"] = bool(new_entry["enabled"])

        merged[existing_index] = existing
        key = _merge_key(existing)
        if key:
            by_key[key] = existing_index

    return merged


def write_registry(
    registry_path: Path,
    discovered_candidates: list[dict[str, Any]],
    threshold: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    if registry_path.exists():
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
    else:
        raw = {"sources": []}

    document = _normalize_registry_document(raw)
    existing_sources = document["sources"]
    merged_sources = merge_registry_sources(
        existing_sources=existing_sources,
        discovered_candidates=discovered_candidates,
        threshold=threshold,
    )
    output_doc = {"sources": merged_sources}

    if not dry_run:
        registry_path.parent.mkdir(parents=True, exist_ok=True)
        registry_path.write_text(json.dumps(output_doc, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    return {
        "existing_sources": len(existing_sources),
        "discovered_candidates": len(discovered_candidates),
        "final_sources": len(merged_sources),
        "dry_run": dry_run,
    }
