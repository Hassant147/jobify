from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY_PATH = PROJECT_ROOT / "sources" / "sources.json"
DEFAULT_ALLOWED_KINDS = ("careers_page", "jobs_portal", "psc_listings")
BLOCKED_NOTES_SNIPPETS = ("robots blocked", "login required")
FORBIDDEN_KINDS = {"tenders"}


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return False


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_kind(value: Any) -> str:
    normalized = str(value or "").strip().lower()
    aliases = {"psc": "psc_listings"}
    return aliases.get(normalized, normalized)


def _parse_allowed_kinds(raw_values: list[str]) -> set[str]:
    parsed: set[str] = set()
    for item in raw_values:
        for token in str(item or "").split(","):
            normalized = _normalize_kind(token)
            if normalized:
                parsed.add(normalized)
    return parsed


def _is_blocked_notes(notes: str) -> bool:
    lowered = notes.lower()
    return any(snippet in lowered for snippet in BLOCKED_NOTES_SNIPPETS)


def _normalize_registry_document(raw: Any) -> tuple[dict[str, Any] | list[Any], list[dict[str, Any]]]:
    if isinstance(raw, dict):
        sources = raw.get("sources", [])
        if not isinstance(sources, list):
            sources = []
            raw["sources"] = sources
        return raw, [entry for entry in sources if isinstance(entry, dict)]

    if isinstance(raw, list):
        return raw, [entry for entry in raw if isinstance(entry, dict)]

    fallback: dict[str, Any] = {"sources": []}
    return fallback, []


def _dump_json(path: Path, payload: dict[str, Any] | list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(payload, indent=2, ensure_ascii=True) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        tmp_path = Path(handle.name)
        handle.write(rendered)

    os.replace(tmp_path, path)


def enable_top_sources(
    sources: list[dict[str, Any]],
    *,
    min_score: float,
    limit: int,
    allowed_kinds: set[str],
    max_candidates_default: int = 20,
    apply_changes: bool = True,
) -> dict[str, Any]:
    ranked_candidates: list[tuple[float, int, dict[str, Any]]] = []
    skipped_kind = 0
    skipped_tenders = 0
    skipped_notes = 0
    skipped_score = 0
    skipped_discovered = 0
    skipped_enabled = 0

    for index, source in enumerate(sources):
        if not _to_bool(source.get("discovered")):
            skipped_discovered += 1
            continue
        if _to_bool(source.get("enabled")):
            skipped_enabled += 1
            continue

        kind = _normalize_kind(source.get("kind"))
        notes = str(source.get("notes") or "")
        score = _to_float(source.get("confidence_score"))
        if score is None:
            score = 0.0

        if kind in FORBIDDEN_KINDS:
            skipped_tenders += 1
            continue
        if _is_blocked_notes(notes):
            skipped_notes += 1
            continue
        if kind not in allowed_kinds:
            skipped_kind += 1
            continue
        if score < min_score:
            skipped_score += 1
            continue

        ranked_candidates.append((score, index, source))

    ranked_candidates.sort(key=lambda item: (-item[0], item[1]))
    selected = ranked_candidates[: max(0, int(limit))]

    selected_records: list[dict[str, Any]] = []
    for score, index, source in selected:
        if apply_changes:
            source["enabled"] = True
            current_max = source.get("max_candidates")
            if not isinstance(current_max, int) or current_max <= 0:
                source["max_candidates"] = int(max_candidates_default)
        selected_records.append(
            {
                "id": str(source.get("id") or ""),
                "kind": _normalize_kind(source.get("kind")),
                "score": round(float(score), 3),
                "listing_url": str(source.get("listing_url") or ""),
                "index": index,
            }
        )

    return {
        "total_sources": len(sources),
        "allowed_kinds": sorted(allowed_kinds),
        "min_score": float(min_score),
        "limit": int(limit),
        "eligible": len(ranked_candidates),
        "selected": len(selected_records),
        "selected_records": selected_records,
        "skipped_discovered": skipped_discovered,
        "skipped_enabled": skipped_enabled,
        "skipped_tenders": skipped_tenders,
        "skipped_notes": skipped_notes,
        "skipped_kind": skipped_kind,
        "skipped_score": skipped_score,
        "applied": bool(apply_changes),
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Enable top discovered job sources by confidence.")
    parser.add_argument(
        "--registry-path",
        type=str,
        default=str(DEFAULT_REGISTRY_PATH),
        help="Path to sources registry JSON.",
    )
    parser.add_argument("--min-score", type=float, default=0.90)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--kind",
        action="append",
        default=None,
        help="Allowed source kind(s); repeat or pass a comma-separated list.",
    )
    parser.add_argument(
        "--write",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Write updated registry file (default: true).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview only; do not persist changes.")
    return parser.parse_args(argv or [])


def _print_summary(summary: dict[str, Any], mode: str, registry_path: Path) -> None:
    print(
        "ENABLE_TOP_SUMMARY "
        f"mode={mode} "
        f"registry={registry_path} "
        f"eligible={summary['eligible']} "
        f"selected={summary['selected']} "
        f"min_score={summary['min_score']:.2f} "
        f"limit={summary['limit']} "
        f"allowed_kinds={','.join(summary['allowed_kinds'])} "
        f"skipped_tenders={summary['skipped_tenders']} "
        f"skipped_notes={summary['skipped_notes']} "
        f"skipped_kind={summary['skipped_kind']} "
        f"skipped_score={summary['skipped_score']}"
    )
    for item in summary["selected_records"]:
        print(
            "ENABLED_SOURCE "
            f"id={item['id']} "
            f"kind={item['kind']} "
            f"score={item['score']:.3f} "
            f"url={item['listing_url']}"
        )


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    registry_path = Path(args.registry_path)
    raw_kinds = list(args.kind) if args.kind else list(DEFAULT_ALLOWED_KINDS)
    allowed_kinds = _parse_allowed_kinds(raw_kinds)
    if not allowed_kinds:
        allowed_kinds = set(DEFAULT_ALLOWED_KINDS)
    allowed_kinds = {_normalize_kind(kind) for kind in allowed_kinds if _normalize_kind(kind)}
    allowed_kinds -= FORBIDDEN_KINDS

    try:
        if registry_path.exists():
            raw = json.loads(registry_path.read_text(encoding="utf-8"))
        else:
            raw = {"sources": []}
    except json.JSONDecodeError as exc:
        print(f"ENABLE_TOP_ERROR invalid_json path={registry_path} error={exc}")
        return 2
    except OSError as exc:
        print(f"ENABLE_TOP_ERROR read_failed path={registry_path} error={exc}")
        return 2

    document, sources = _normalize_registry_document(raw)
    apply_changes = bool(args.write) and not bool(args.dry_run)
    summary = enable_top_sources(
        sources=sources,
        min_score=float(args.min_score),
        limit=int(args.limit),
        allowed_kinds=allowed_kinds,
        max_candidates_default=20,
        apply_changes=apply_changes,
    )

    if apply_changes:
        try:
            _dump_json(registry_path, document)
        except OSError as exc:
            print(f"ENABLE_TOP_ERROR write_failed path={registry_path} error={exc}")
            return 2

    mode = "dry-run" if bool(args.dry_run) else ("write" if bool(args.write) else "no-write")
    _print_summary(summary=summary, mode=mode, registry_path=registry_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
