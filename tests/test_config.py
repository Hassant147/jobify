import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import ConfigError, RuntimeMode, load_settings


def test_load_settings_uses_crawl_only_when_db_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    loaded = load_settings()
    assert loaded.mode == RuntimeMode.CRAWL_ONLY


def test_load_settings_uses_db_only_with_db_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_DB_URL", "postgres://demo")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    loaded = load_settings()
    assert loaded.mode == RuntimeMode.DB_ONLY


def test_load_settings_uses_full_with_db_and_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_DB_URL", "postgres://demo")
    monkeypatch.setenv("GROQ_API_KEY", "demo-groq-key")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)

    loaded = load_settings()
    assert loaded.mode == RuntimeMode.FULL


def test_load_settings_rejects_partial_sdk_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)

    with pytest.raises(ConfigError):
        load_settings()


def test_load_settings_collector_max_detail_fetch_per_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_DB_URL", "postgres://demo")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("COLLECTOR_MAX_DETAIL_FETCH_PER_RUN", "1234")

    loaded = load_settings()
    assert loaded.collector_max_detail_fetch_per_run == 1234
