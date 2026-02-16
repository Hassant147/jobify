from __future__ import annotations

import json
import random
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from processor.throttler import groq_rpm_throttle, job_processing_throttle

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqClientError(RuntimeError):
    """Raised for non-budget Groq client failures."""


class GroqBudgetSoftCapExceeded(GroqClientError):
    """Raised when soft budget cap has been reached for the day."""


class GroqBudgetHardCapExceeded(GroqClientError):
    """Raised when hard daily request cap has been reached."""


@dataclass
class _UsageState:
    date: str
    request_count: int


class GroqLLMClient:
    """Groq chat-completions client with strict JSON mode and usage guards."""

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        rpm_limit: int | None = None,
        daily_request_limit: int | None = None,
        daily_budget_soft_cap: int | None = None,
        usage_file: Path | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.logger = get_logger("processor.llm_client")
        self.api_key = (api_key or settings.groq_api_key or "").strip()
        self.model_name = (model_name or settings.groq_model).strip()
        self.timeout_seconds = float(timeout_seconds or settings.http_timeout_seconds)
        self.max_retries = int(max_retries if max_retries is not None else settings.http_max_retries)
        self.rpm_limit = int(rpm_limit if rpm_limit is not None else settings.groq_rpm_limit)
        self.daily_request_limit = int(
            daily_request_limit if daily_request_limit is not None else settings.groq_daily_request_limit
        )
        self.daily_budget_soft_cap = int(
            daily_budget_soft_cap
            if daily_budget_soft_cap is not None
            else settings.groq_daily_budget_soft_cap
        )
        self.usage_file = usage_file or (PROJECT_ROOT / "data" / "groq_usage.json")
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        self._usage_lock = threading.Lock()
        self._rpm_lock = threading.Lock()
        self._custom_rpm_last_run = 0.0

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        """Generate a strict JSON response from Groq with retries and rate/budget controls."""
        if not self.api_key:
            raise GroqClientError("GROQ_API_KEY is missing")

        payload = self._build_payload(system_prompt=system_prompt, user_prompt=user_prompt)

        for attempt in range(self.max_retries + 1):
            self._reserve_budget_slot()
            self._wait_for_rpm_slot()
            job_processing_throttle.wait_for_slot()

            try:
                return self._request_completion(payload)
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise GroqClientError("Groq request failed after retries") from exc
                wait_seconds = (2**attempt) + random.uniform(0.0, 0.5)
                self.logger.warning(
                    "Retrying Groq request | attempt=%s/%s | sleep=%.2fs",
                    attempt + 1,
                    self.max_retries,
                    wait_seconds,
                )
                time.sleep(wait_seconds)
            except GroqClientError:
                raise

        raise GroqClientError("Groq retries exhausted")

    def _request_completion(self, payload: dict[str, Any]) -> str:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        response = self._post_payload(payload=payload, headers=headers)

        if response.status_code == 400 and self._is_unsupported_response_format_error(response):
            fallback_payload = dict(payload)
            fallback_payload.pop("response_format", None)
            self.logger.warning("Groq rejected response_format; retrying once without response_format")
            response = self._post_payload(payload=fallback_payload, headers=headers)

        if response.status_code in {400, 401, 403, 404, 422}:
            raise GroqClientError(f"Groq non-retriable API error (status {response.status_code})")

        if response.status_code >= 500 or response.status_code == 429:
            response.raise_for_status()

        response.raise_for_status()
        try:
            payload_json = response.json()
        except ValueError as exc:
            raise GroqClientError("Groq returned non-JSON payload") from exc

        choices = payload_json.get("choices")
        if not isinstance(choices, list) or not choices:
            raise GroqClientError("Groq response missing choices")

        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if not isinstance(item, dict):
                    continue
                text_value = item.get("text")
                if isinstance(text_value, str):
                    parts.append(text_value)
            content = "".join(parts).strip()

        if not isinstance(content, str) or not content.strip():
            raise GroqClientError("Groq returned empty content")

        return content.strip()

    def _post_payload(self, payload: dict[str, Any], headers: dict[str, str]) -> requests.Response:
        return self.session.post(
            GROQ_CHAT_COMPLETIONS_URL,
            headers=headers,
            json=payload,
            timeout=self.timeout_seconds,
        )

    def _is_unsupported_response_format_error(self, response: requests.Response) -> bool:
        try:
            body = response.json()
            message = str(body.get("error", {}).get("message") or body.get("message") or "")
        except Exception:
            message = response.text or ""

        normalized = message.lower()
        return (
            "response_format" in normalized
            and ("unsupported" in normalized or "not supported" in normalized or "unknown parameter" in normalized)
        )

    def _build_payload(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

    def _reserve_budget_slot(self) -> None:
        today = datetime.now(timezone.utc).date().isoformat()
        with self._usage_lock:
            state = self._load_usage_state(today=today)
            if state.request_count >= self.daily_request_limit:
                self.logger.warning(
                    "Groq hard cap reached | date=%s | requests=%s | hard_limit=%s",
                    state.date,
                    state.request_count,
                    self.daily_request_limit,
                )
                raise GroqBudgetHardCapExceeded("GROQ_DAILY_REQUEST_LIMIT reached")

            if state.request_count >= self.daily_budget_soft_cap:
                self.logger.warning(
                    "Groq soft cap reached | date=%s | requests=%s | soft_cap=%s",
                    state.date,
                    state.request_count,
                    self.daily_budget_soft_cap,
                )
                raise GroqBudgetSoftCapExceeded("GROQ_DAILY_BUDGET_SOFT_CAP reached")

            state.request_count += 1
            self._write_usage_state(state)

    def _wait_for_rpm_slot(self) -> None:
        if self.rpm_limit == settings.groq_rpm_limit:
            groq_rpm_throttle.wait_for_slot()
            return

        interval_seconds = 60.0 / max(1, self.rpm_limit)
        with self._rpm_lock:
            now = time.monotonic()
            elapsed = now - self._custom_rpm_last_run
            wait_for = interval_seconds - elapsed
            if wait_for > 0:
                time.sleep(wait_for)
            self._custom_rpm_last_run = time.monotonic()

    def _load_usage_state(self, today: str) -> _UsageState:
        if not self.usage_file.exists():
            return _UsageState(date=today, request_count=0)

        try:
            payload = json.loads(self.usage_file.read_text(encoding="utf-8"))
        except Exception:
            return _UsageState(date=today, request_count=0)

        date_value = str(payload.get("date") or today)
        try:
            request_count = int(payload.get("request_count") or 0)
        except (TypeError, ValueError):
            request_count = 0

        if date_value != today:
            return _UsageState(date=today, request_count=0)

        return _UsageState(date=date_value, request_count=max(0, request_count))

    def _write_usage_state(self, state: _UsageState) -> None:
        tmp_path = self.usage_file.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(
                {
                    "date": state.date,
                    "request_count": state.request_count,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                indent=2,
                ensure_ascii=True,
            ),
            encoding="utf-8",
        )
        tmp_path.replace(self.usage_file)
