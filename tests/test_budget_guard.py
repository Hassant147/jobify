from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import processor.llm_client as llm_client_module
from processor.llm_client import GroqBudgetHardCapExceeded, GroqBudgetSoftCapExceeded, GroqLLMClient


class _NoopThrottle:
    def wait_for_slot(self) -> None:
        return None


class _FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, status_code: int = 200, payload: dict | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload or {
            "choices": [
                {
                    "message": {
                        "content": '{"title":"ok"}',
                    }
                }
            ]
        }
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")
        return None

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, responses: list[_FakeResponse] | None = None) -> None:
        self.calls = 0
        self.responses = responses or []
        self.request_payloads: list[dict] = []

    def post(self, *args, **kwargs) -> _FakeResponse:  # noqa: ANN002, ANN003
        self.calls += 1
        self.request_payloads.append(dict(kwargs.get("json") or {}))
        if self.responses:
            return self.responses.pop(0)
        return _FakeResponse()


def _write_usage(path: Path, date_value: str, request_count: int) -> None:
    path.write_text(
        json.dumps({"date": date_value, "request_count": request_count}),
        encoding="utf-8",
    )


def test_budget_soft_cap_blocks_requests(monkeypatch, tmp_path: Path) -> None:
    usage_file = tmp_path / "groq_usage.json"
    today = datetime.now(timezone.utc).date().isoformat()
    _write_usage(usage_file, today, request_count=2)
    session = _FakeSession()

    monkeypatch.setattr(llm_client_module, "groq_rpm_throttle", _NoopThrottle())
    monkeypatch.setattr(llm_client_module, "job_processing_throttle", _NoopThrottle())

    client = GroqLLMClient(
        api_key="demo-key",
        model_name="groq/compound-mini",
        usage_file=usage_file,
        session=session,
        max_retries=0,
        rpm_limit=30,
        daily_budget_soft_cap=2,
        daily_request_limit=5,
    )

    with pytest.raises(GroqBudgetSoftCapExceeded):
        client.generate_json(system_prompt="sys", user_prompt="user")

    assert session.calls == 0


def test_budget_hard_cap_refuses_requests(monkeypatch, tmp_path: Path) -> None:
    usage_file = tmp_path / "groq_usage.json"
    today = datetime.now(timezone.utc).date().isoformat()
    _write_usage(usage_file, today, request_count=5)
    session = _FakeSession()

    monkeypatch.setattr(llm_client_module, "groq_rpm_throttle", _NoopThrottle())
    monkeypatch.setattr(llm_client_module, "job_processing_throttle", _NoopThrottle())

    client = GroqLLMClient(
        api_key="demo-key",
        model_name="groq/compound-mini",
        usage_file=usage_file,
        session=session,
        max_retries=0,
        rpm_limit=30,
        daily_budget_soft_cap=2,
        daily_request_limit=5,
    )

    with pytest.raises(GroqBudgetHardCapExceeded):
        client.generate_json(system_prompt="sys", user_prompt="user")

    assert session.calls == 0


def test_budget_counter_increments_on_allowed_request(monkeypatch, tmp_path: Path) -> None:
    usage_file = tmp_path / "groq_usage.json"
    today = datetime.now(timezone.utc).date().isoformat()
    _write_usage(usage_file, today, request_count=1)
    session = _FakeSession()

    monkeypatch.setattr(llm_client_module, "groq_rpm_throttle", _NoopThrottle())
    monkeypatch.setattr(llm_client_module, "job_processing_throttle", _NoopThrottle())

    client = GroqLLMClient(
        api_key="demo-key",
        model_name="groq/compound-mini",
        usage_file=usage_file,
        session=session,
        max_retries=0,
        rpm_limit=30,
        daily_budget_soft_cap=3,
        daily_request_limit=5,
    )

    payload = client.generate_json(system_prompt="sys", user_prompt="user")

    assert payload == '{"title":"ok"}'
    assert session.calls == 1

    persisted = json.loads(usage_file.read_text(encoding="utf-8"))
    assert persisted["date"] == today
    assert int(persisted["request_count"]) == 2


def test_response_format_unsupported_retries_without_param(monkeypatch, tmp_path: Path) -> None:
    usage_file = tmp_path / "groq_usage.json"
    today = datetime.now(timezone.utc).date().isoformat()
    _write_usage(usage_file, today, request_count=0)

    unsupported_payload = {
        "error": {
            "message": "unsupported parameter: response_format",
        }
    }
    session = _FakeSession(
        responses=[
            _FakeResponse(status_code=400, payload=unsupported_payload),
            _FakeResponse(status_code=200),
        ]
    )

    monkeypatch.setattr(llm_client_module, "groq_rpm_throttle", _NoopThrottle())
    monkeypatch.setattr(llm_client_module, "job_processing_throttle", _NoopThrottle())

    client = GroqLLMClient(
        api_key="demo-key",
        model_name="groq/compound-mini",
        usage_file=usage_file,
        session=session,
        max_retries=0,
        rpm_limit=30,
        daily_budget_soft_cap=10,
        daily_request_limit=20,
    )

    payload = client.generate_json(system_prompt="sys", user_prompt="user")

    assert payload == '{"title":"ok"}'
    assert session.calls == 2
    assert "response_format" in session.request_payloads[0]
    assert "response_format" not in session.request_payloads[1]
