from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


@dataclass
class SmokeMetrics:
    health_code: int
    search_total: int
    facets_count: int


class _HttpClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def get(self, path: str) -> tuple[int, Any]:
        response = requests.get(f"{self.base_url}{path}", timeout=20)
        try:
            payload = response.json()
        except Exception:
            payload = {"_raw_text": response.text}
        return response.status_code, payload


class _LocalClient:
    def __init__(self) -> None:
        from fastapi.testclient import TestClient

        from api.main import app

        self._client = TestClient(app)

    def get(self, path: str) -> tuple[int, Any]:
        response = self._client.get(path)
        try:
            payload = response.json()
        except Exception:
            payload = {"_raw_text": response.text}
        return response.status_code, payload


def _run_checks(client: _HttpClient | _LocalClient) -> tuple[list[CheckResult], SmokeMetrics]:
    checks: list[CheckResult] = []

    health_code, health_payload = client.get("/health")
    health_ok = health_code == 200
    health_status = health_payload.get("status") if isinstance(health_payload, dict) else None
    checks.append(CheckResult("health_200", health_ok, f"status_code={health_code} status={health_status}"))

    search_code, search_payload = client.get("/jobs/search?page=1&page_size=5")
    search_total = -1
    if isinstance(search_payload, dict):
        try:
            search_total = int(search_payload.get("total", -1))
        except (TypeError, ValueError):
            search_total = -1
    search_ok = search_code == 200 and search_total >= 1
    checks.append(
        CheckResult(
            "jobs_search_total_ge_1",
            search_ok,
            f"status_code={search_code} total={search_total}",
        )
    )

    facets_code, facets_payload = client.get("/jobs/facets/source-types")
    facets_results = facets_payload.get("results") if isinstance(facets_payload, dict) else None
    facets_count = len(facets_results) if isinstance(facets_results, list) else -1
    facets_ok = facets_code == 200 and facets_count >= 1
    checks.append(
        CheckResult(
            "source_types_facet_non_empty",
            facets_ok,
            f"status_code={facets_code} facets_count={facets_count}",
        )
    )

    return checks, SmokeMetrics(
        health_code=health_code,
        search_total=max(0, search_total),
        facets_count=max(0, facets_count),
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run concise E2E smoke checks against API endpoints.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("API_BASE_URL", ""),
        help="Optional HTTP base URL for a running API (for example: http://127.0.0.1:8000).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    base_url = str(args.base_url or "").strip()

    if base_url:
        client = _HttpClient(base_url=base_url)
        mode = f"http:{base_url}"
    else:
        client = _LocalClient()
        mode = "local_test_client"

    print(f"SMOKE_CHECK mode={mode}")

    try:
        checks, metrics = _run_checks(client)
    except Exception as exc:
        print(f"SMOKE_CHECK FAIL exception={exc}")
        return 1

    failed = [check for check in checks if not check.ok]
    for check in checks:
        status = "PASS" if check.ok else "FAIL"
        print(f"{status} {check.name} {check.detail}")

    if failed:
        print(f"SMOKE_CHECK FAIL {len(failed)}/{len(checks)} checks failed")
        print(
            f"SMOKE_METRICS mode={mode} health_code={metrics.health_code} "
            f"search_total={metrics.search_total} facets_count={metrics.facets_count}"
        )
        return 1

    print(f"SMOKE_CHECK PASS {len(checks)}/{len(checks)} checks passed")
    print(
        f"SMOKE_METRICS mode={mode} health_code={metrics.health_code} "
        f"search_total={metrics.search_total} facets_count={metrics.facets_count}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
