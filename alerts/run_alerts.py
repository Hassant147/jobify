from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from alerts.emailer import EmailConfigurationError, send_email
from alerts.templates import render_daily_digest, render_new_jobs_email
from core.config import get_logger
from database.supabase_client import get_supabase_client

logger = get_logger("alerts.run_alerts")

DATA_DIR = PROJECT_ROOT / "data"
ALERTS_LAST_RUN_PATH = DATA_DIR / "alerts_last_run.json"

ALLOWED_FILTER_KEYS = {
    "q",
    "city",
    "ministry",
    "source_type",
    "min_experience",
    "max_experience",
    "education",
    "deadline_from",
    "deadline_to",
    "include_expired",
    "sort",
    "page",
    "page_size",
}

FREQUENCY_CHOICES = {"all", "instant", "daily"}


def _extract_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        data = response.get("data") or []
    else:
        data = getattr(response, "data", None) or []
    return [dict(item) for item in data]


def _coerce_filters(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    filtered: dict[str, Any] = {}
    for key, item in value.items():
        if key in ALLOWED_FILTER_KEYS:
            filtered[key] = item
    return filtered


def _coerce_page_size(value: Any) -> int:
    try:
        parsed = int(value)
        return max(1, min(50, parsed))
    except (TypeError, ValueError):
        return 20


def _parse_timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _max_timestamp(first: datetime | None, second: datetime | None) -> datetime | None:
    if first and second:
        return max(first, second)
    return first or second


def _normalize_frequency(value: Any) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"instant", "daily"}:
            return normalized
    return "instant"


def _created_after_for_frequency(
    *,
    frequency: str,
    last_checked_at: datetime | None,
    last_notified_at: datetime | None,
) -> str | None:
    if frequency == "daily":
        base = last_notified_at or last_checked_at
    else:
        base = _max_timestamp(last_checked_at, last_notified_at)
    return base.astimezone(timezone.utc).isoformat() if base else None


def _resolve_recipient(saved_search: dict[str, Any]) -> str | None:
    notify_email = str(saved_search.get("notify_email") or "").strip()
    if notify_email:
        return notify_email

    user_email = str(saved_search.get("user_email") or "").strip()
    if user_email:
        return user_email

    query_json = saved_search.get("query_json")
    if isinstance(query_json, dict):
        claim_email = str(query_json.get("user_email") or query_json.get("email") or "").strip()
        if claim_email:
            return claim_email

    return None


def _build_rpc_params(filters: dict[str, Any], created_after: str | None) -> dict[str, Any]:
    return {
        "p_q": filters.get("q"),
        "p_city": filters.get("city"),
        "p_ministry": filters.get("ministry"),
        "p_source_type": filters.get("source_type"),
        "p_min_experience": filters.get("min_experience"),
        "p_max_experience": filters.get("max_experience"),
        "p_education": filters.get("education"),
        "p_deadline_from": filters.get("deadline_from"),
        "p_deadline_to": filters.get("deadline_to"),
        "p_include_expired": bool(filters.get("include_expired", False)),
        "p_created_after": created_after,
        "p_sort": filters.get("sort") or "newest",
        "p_page": 1,
        "p_page_size": _coerce_page_size(filters.get("page_size", 20)),
    }


def _limit_saved_searches(
    saved_searches: list[dict[str, Any]],
    *,
    limit_users: int | None,
    limit_searches: int | None,
    frequency_filter: str,
) -> list[dict[str, Any]]:
    limited: list[dict[str, Any]] = []
    seen_user_ids: set[str] = set()

    for row in saved_searches:
        if row.get("notify_enabled") is False:
            continue

        frequency = _normalize_frequency(row.get("frequency"))
        if frequency_filter != "all" and frequency != frequency_filter:
            continue

        user_id = str(row.get("user_id") or "").strip()
        if not user_id:
            continue

        if limit_users is not None and user_id not in seen_user_ids:
            if len(seen_user_ids) >= limit_users:
                continue
            seen_user_ids.add(user_id)
        elif user_id not in seen_user_ids:
            seen_user_ids.add(user_id)

        limited.append(row)
        if limit_searches is not None and len(limited) >= limit_searches:
            break

    return limited


def _daily_digest_due(last_notified_values: list[datetime], now: datetime) -> bool:
    if not last_notified_values:
        return True
    latest = max(last_notified_values)
    return now - latest >= timedelta(days=1)


def _write_last_run_summary(summary: dict[str, Any]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = dict(summary)
        payload["written_at"] = datetime.now(timezone.utc).isoformat()
        ALERTS_LAST_RUN_PATH.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        logger.exception("Failed to write alerts last-run summary at %s", ALERTS_LAST_RUN_PATH)


def _update_last_notified(
    client: Any,
    *,
    saved_search_id: str,
    user_id: str,
    now_iso: str,
) -> None:
    (
        client.table("saved_searches")
        .update({"last_notified_at": now_iso})
        .eq("id", saved_search_id)
        .eq("user_id", user_id)
        .execute()
    )


def run_alerts(
    *,
    dry_run: bool = False,
    limit_users: int | None = None,
    limit_searches: int | None = None,
    frequency_filter: str = "all",
) -> int:
    if frequency_filter not in FREQUENCY_CHOICES:
        print(f"Unsupported frequency filter: {frequency_filter}", file=sys.stderr)
        return 2

    started_at = datetime.now(timezone.utc).isoformat()
    summary: dict[str, Any] = {
        "status": "running",
        "started_at": started_at,
        "completed_at": None,
        "dry_run": dry_run,
        "frequency_filter": frequency_filter,
        "limit_users": limit_users,
        "limit_searches": limit_searches,
        "processed_searches": 0,
        "instant_match_searches": 0,
        "daily_match_searches": 0,
        "instant_emails_sent": 0,
        "daily_digest_emails_sent": 0,
        "daily_digest_recipients_skipped_interval": 0,
        "saved_searches_notified": 0,
        "errors": 0,
        "error_message": None,
    }

    def finalize(exit_code: int, status: str, error_message: str | None = None) -> int:
        summary["status"] = status
        summary["error_message"] = error_message
        summary["completed_at"] = datetime.now(timezone.utc).isoformat()
        _write_last_run_summary(summary)
        return exit_code

    client = get_supabase_client()
    if client is None:
        message = "Supabase is not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY."
        logger.error(message)
        summary["errors"] += 1
        return finalize(1, "failed", message)

    try:
        saved_searches_res = (
            client.table("saved_searches")
            .select(
                "id,user_id,name,query_json,notify_enabled,notify_email,frequency,last_notified_at,user_email,created_at"
            )
            .order("created_at", desc=False)
            .execute()
        )
        saved_searches = _limit_saved_searches(
            _extract_rows(saved_searches_res),
            limit_users=limit_users,
            limit_searches=limit_searches,
            frequency_filter=frequency_filter,
        )
    except Exception:
        logger.exception("Failed to load saved searches")
        summary["errors"] += 1
        return finalize(1, "failed", "Failed to load saved searches")

    if not saved_searches:
        print("No saved searches found.")
        return finalize(0, "ok", None)

    try:
        state_res = client.table("search_alert_state").select("id,saved_search_id,last_checked_at").execute()
        state_rows = _extract_rows(state_res)
    except Exception:
        logger.exception("Failed to load search alert state; continuing with empty state")
        state_rows = []

    state_by_search_id: dict[str, dict[str, Any]] = {}
    for row in state_rows:
        saved_search_id = row.get("saved_search_id")
        if isinstance(saved_search_id, str) and saved_search_id:
            state_by_search_id[saved_search_id] = row

    daily_digest_groups: dict[str, dict[str, Any]] = {}

    for saved_search in saved_searches:
        saved_search_id = str(saved_search.get("id") or "").strip()
        user_id = str(saved_search.get("user_id") or "").strip()
        if not saved_search_id or not user_id:
            logger.warning("Skipping invalid saved_search row: %s", saved_search)
            continue

        summary["processed_searches"] += 1
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        try:
            state_row = state_by_search_id.get(saved_search_id, {})
            frequency = _normalize_frequency(saved_search.get("frequency"))
            last_checked_at = _parse_timestamp(state_row.get("last_checked_at"))
            last_notified_at = _parse_timestamp(saved_search.get("last_notified_at"))
            filters = _coerce_filters(saved_search.get("query_json"))

            created_after = _created_after_for_frequency(
                frequency=frequency,
                last_checked_at=last_checked_at,
                last_notified_at=last_notified_at,
            )
            params = _build_rpc_params(filters, created_after)
            result_res = client.rpc("search_jobs", params).execute()
            matches = _extract_rows(result_res)

            recipient = _resolve_recipient(saved_search)
            search_name = str(saved_search.get("name") or "Saved search")
            print(
                "search_id=%s user_id=%s frequency=%s matches=%s dry_run=%s"
                % (saved_search_id, user_id, frequency, len(matches), dry_run)
            )
            for job in matches[:3]:
                title = str(job.get("title") or "Unknown Title")
                source_link = str(job.get("source_link") or "")
                print(f"  - {title} | {source_link}")

            if matches:
                if not recipient:
                    raise ValueError(
                        "notify_email is required for saved_search_id=%s because no stored user email is available"
                        % saved_search_id
                    )

                if frequency == "instant":
                    summary["instant_match_searches"] += 1
                    subject = f"New jobs matching your saved search: {search_name}"
                    html_body, text_body = render_new_jobs_email(
                        saved_search_name=search_name,
                        jobs=matches,
                        top_n=10,
                    )
                    if dry_run:
                        print(
                            "[DRY-RUN] Would email %s with %s matches for saved_search_id=%s"
                            % (recipient, len(matches), saved_search_id)
                        )
                    else:
                        send_email(recipient, subject, html_body, text_body)
                        _update_last_notified(
                            client,
                            saved_search_id=saved_search_id,
                            user_id=user_id,
                            now_iso=now_iso,
                        )
                        summary["instant_emails_sent"] += 1
                        summary["saved_searches_notified"] += 1
                else:
                    summary["daily_match_searches"] += 1
                    group = daily_digest_groups.setdefault(
                        recipient,
                        {
                            "recipient": recipient,
                            "user_id": user_id,
                            "entries": [],
                        },
                    )
                    group["entries"].append(
                        {
                            "saved_search_id": saved_search_id,
                            "user_id": user_id,
                            "saved_search_name": search_name,
                            "matches": matches,
                            "last_notified_at": last_notified_at,
                        }
                    )
        except EmailConfigurationError as exc:
            summary["errors"] += 1
            logger.error("Email configuration error for saved_search_id=%s: %s", saved_search_id, exc)
            print(f"ERROR: {exc}")
        except Exception:
            summary["errors"] += 1
            logger.exception("Failed to process alert for saved_search_id=%s", saved_search_id)
        finally:
            if dry_run:
                print(
                    "[DRY-RUN] Would set last_checked_at=%s for saved_search_id=%s"
                    % (now_iso, saved_search_id)
                )
            else:
                try:
                    client.table("search_alert_state").upsert(
                        {
                            "saved_search_id": saved_search_id,
                            "last_checked_at": now_iso,
                        },
                        on_conflict="saved_search_id",
                    ).execute()
                except Exception:
                    summary["errors"] += 1
                    logger.exception(
                        "Failed to update last_checked_at for saved_search_id=%s", saved_search_id
                    )

    digest_now = datetime.now(timezone.utc)
    for recipient, payload in daily_digest_groups.items():
        entries = payload["entries"]
        last_notified_values = [
            entry["last_notified_at"] for entry in entries if isinstance(entry.get("last_notified_at"), datetime)
        ]
        if not _daily_digest_due(last_notified_values, digest_now):
            summary["daily_digest_recipients_skipped_interval"] += 1
            logger.info("Skipping daily digest for %s because last digest was sent less than 24h ago", recipient)
            continue

        sections = [
            {
                "saved_search_name": entry["saved_search_name"],
                "jobs": entry["matches"],
            }
            for entry in entries
        ]
        subject = "Your daily jobs digest"
        html_body, text_body = render_daily_digest(sections=sections, top_n_per_search=10)

        if dry_run:
            print(
                "[DRY-RUN] Would send one daily digest to %s for %s saved searches"
                % (recipient, len(entries))
            )
            continue

        try:
            send_email(recipient, subject, html_body, text_body)
            summary["daily_digest_emails_sent"] += 1
        except EmailConfigurationError as exc:
            summary["errors"] += 1
            logger.error("Email configuration error while sending daily digest to %s: %s", recipient, exc)
            print(f"ERROR: {exc}")
            continue
        except Exception:
            summary["errors"] += 1
            logger.exception("Failed to send daily digest to %s", recipient)
            continue

        digest_notified_iso = datetime.now(timezone.utc).isoformat()
        for entry in entries:
            try:
                _update_last_notified(
                    client,
                    saved_search_id=str(entry["saved_search_id"]),
                    user_id=str(entry["user_id"]),
                    now_iso=digest_notified_iso,
                )
                summary["saved_searches_notified"] += 1
            except Exception:
                summary["errors"] += 1
                logger.exception(
                    "Failed to update last_notified_at for daily digest saved_search_id=%s",
                    entry["saved_search_id"],
                )

    print(
        "Alert run complete | processed=%s instant_sent=%s daily_digests=%s notified_searches=%s errors=%s dry_run=%s"
        % (
            summary["processed_searches"],
            summary["instant_emails_sent"],
            summary["daily_digest_emails_sent"],
            summary["saved_searches_notified"],
            summary["errors"],
            dry_run,
        )
    )

    if summary["errors"]:
        return finalize(1, "failed", "One or more alerts failed")
    return finalize(0, "ok", None)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run saved-search email alerts.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview matches and recipients without sending emails or updating state.",
    )
    parser.add_argument(
        "--limit-users",
        type=int,
        default=None,
        help="Process at most this many users (in first-seen order).",
    )
    parser.add_argument(
        "--limit-searches",
        type=int,
        default=None,
        help="Process at most this many saved searches.",
    )
    parser.add_argument(
        "--frequency",
        choices=sorted(FREQUENCY_CHOICES),
        default="all",
        help="Restrict processing to one alert frequency.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.limit_users is not None and args.limit_users <= 0:
        print("--limit-users must be greater than 0.", file=sys.stderr)
        return 2
    if args.limit_searches is not None and args.limit_searches <= 0:
        print("--limit-searches must be greater than 0.", file=sys.stderr)
        return 2

    try:
        return run_alerts(
            dry_run=args.dry_run,
            limit_users=args.limit_users,
            limit_searches=args.limit_searches,
            frequency_filter=args.frequency,
        )
    except EmailConfigurationError as exc:
        logger.error("%s", exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception:
        logger.exception("Alert runner failed unexpectedly")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
