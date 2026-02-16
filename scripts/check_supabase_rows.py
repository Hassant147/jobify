from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"

REQUIRED_ENV_VARS = ["SUPABASE_URL", "SUPABASE_ANON_KEY"]


def _is_present(name: str) -> bool:
    return bool((os.getenv(name) or "").strip())


def _extract_rows(response: Any) -> list[dict[str, Any]]:
    if isinstance(response, dict):
        data = response.get("data")
    else:
        data = getattr(response, "data", None)
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    return []


def _extract_count(response: Any) -> int | None:
    if isinstance(response, dict):
        value = response.get("count")
    else:
        value = getattr(response, "count", None)

    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _print_missing_env(missing: list[str]) -> int:
    print("MISSING_ENV:")
    for key in missing:
        print(f"- {key}")
    return 2


def _safe_text(value: Any) -> str:
    if value in (None, ""):
        return ""
    text = str(value).replace("\n", " ").replace("\r", " ").strip()
    return text


def _fetch_all_source_links(client: Client, page_size: int = 1000) -> list[str]:
    source_links: list[str] = []
    offset = 0

    while True:
        response = (
            client.table("jobs")
            .select("source_link")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        rows = _extract_rows(response)
        if not rows:
            break

        for row in rows:
            source_link = _safe_text(row.get("source_link"))
            if source_link:
                source_links.append(source_link)

        if len(rows) < page_size:
            break
        offset += page_size

    return source_links


def main() -> int:
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    missing = [name for name in REQUIRED_ENV_VARS if not _is_present(name)]
    if missing:
        return _print_missing_env(missing)

    supabase_url = (os.getenv("SUPABASE_URL") or "").strip()
    supabase_key = (os.getenv("SUPABASE_ANON_KEY") or "").strip()

    try:
        client: Client = create_client(supabase_url, supabase_key)
    except Exception as exc:
        print(f"SUPABASE_CHECK FAIL client_init_error={exc}")
        return 1

    try:
        count_response = client.table("jobs").select("id", count="exact").limit(1).execute()
        total_count = _extract_count(count_response)
        if total_count is None:
            total_count = len(_extract_rows(count_response))
    except Exception as exc:
        print(f"SUPABASE_CHECK FAIL count_query_error={exc}")
        return 1

    try:
        all_source_links = _fetch_all_source_links(client)
    except Exception as exc:
        print(f"SUPABASE_CHECK FAIL source_link_scan_error={exc}")
        return 1

    link_counts = Counter(all_source_links)
    distinct_source_links = len(link_counts)
    duplicates = sum(count - 1 for count in link_counts.values() if count > 1)
    duplicate_source_links = [link for link, count in link_counts.items() if count > 1]
    duplicate_source_links.sort()

    try:
        newest_response = (
            client.table("jobs")
            .select("title,source_link,created_at")
            .order("created_at", desc=True)
            .limit(3)
            .execute()
        )
        newest_rows = _extract_rows(newest_response)
    except Exception as exc:
        print(f"SUPABASE_CHECK FAIL newest_query_error={exc}")
        return 1

    resolved_total = int(total_count) if total_count is not None else len(all_source_links)
    print(
        f"SUPABASE_METRICS total={max(0, resolved_total)} "
        f"distinct_source_links={distinct_source_links} duplicates={duplicates}"
    )
    for idx, row in enumerate(newest_rows, start=1):
        title = _safe_text(row.get("title")) or "Unknown Title"
        source_link = _safe_text(row.get("source_link"))
        created_at = _safe_text(row.get("created_at"))
        print(f"ROW {idx}: title={title} | source_link={source_link} | created_at={created_at}")

    if resolved_total <= 0:
        print("SUPABASE_CHECK FAIL empty_jobs_table")
        return 1
    if duplicates > 0:
        print("DUPLICATE_SOURCE_LINKS:")
        for source_link in duplicate_source_links[:20]:
            print(f"- {source_link}")
        print("SUPABASE_CHECK FAIL duplicate_source_links_detected")
        return 1

    print("SUPABASE_CHECK PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
