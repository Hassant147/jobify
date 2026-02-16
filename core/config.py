from __future__ import annotations

import logging
import os
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"
load_dotenv(dotenv_path=ENV_FILE, override=False)


class ConfigError(RuntimeError):
    """Raised when environment configuration is invalid for runtime behavior."""


class RuntimeMode(str, Enum):
    CRAWL_ONLY = "crawl-only"
    DB_ONLY = "db-only"
    FULL = "full"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_db_url: str | None = None
    groq_api_key: str | None = None
    groq_model: str = "groq/compound-mini"
    groq_rpm_limit: int = 30
    groq_daily_request_limit: int = 250
    groq_daily_budget_soft_cap: int = 200
    ocr_enabled: bool = True
    resend_api_key: str | None = None
    alert_from_email: str | None = None
    alert_reply_to: str | None = None

    embedding_dim: int = 768
    http_timeout_seconds: float = 20.0
    http_max_retries: int = 3
    crawl_delay_seconds: float = 5.0
    crawl_jitter_ratio: float = 0.2
    user_agent: str = "PakGov-Jobs-AI/1.0"
    log_level: str = "INFO"
    collector_max_detail_fetch_per_run: int = 5000

    mode: RuntimeMode
    env_file_exists: bool

    @field_validator("embedding_dim")
    @classmethod
    def _validate_embedding_dim(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("EMBEDDING_DIM must be greater than 0")
        return value

    @field_validator("http_timeout_seconds")
    @classmethod
    def _validate_timeout(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("HTTP_TIMEOUT_SECONDS must be greater than 0")
        return value

    @field_validator("http_max_retries")
    @classmethod
    def _validate_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("HTTP_MAX_RETRIES must be >= 0")
        return value

    @field_validator("crawl_delay_seconds")
    @classmethod
    def _validate_delay(cls, value: float) -> float:
        if value < 0:
            raise ValueError("CRAWL_DELAY_SECONDS must be >= 0")
        return value

    @field_validator("crawl_jitter_ratio")
    @classmethod
    def _validate_jitter(cls, value: float) -> float:
        if value < 0 or value > 1:
            raise ValueError("CRAWL_JITTER_RATIO must be between 0 and 1")
        return value

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        return value.upper()

    @field_validator("collector_max_detail_fetch_per_run")
    @classmethod
    def _validate_collector_max_detail_fetch_per_run(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("COLLECTOR_MAX_DETAIL_FETCH_PER_RUN must be greater than 0")
        return value

    @field_validator("groq_model")
    @classmethod
    def _validate_groq_model(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("GROQ_MODEL must not be empty")
        return normalized

    @field_validator("groq_rpm_limit")
    @classmethod
    def _validate_groq_rpm_limit(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("GROQ_RPM_LIMIT must be greater than 0")
        return value

    @field_validator("groq_daily_request_limit")
    @classmethod
    def _validate_groq_daily_request_limit(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("GROQ_DAILY_REQUEST_LIMIT must be greater than 0")
        return value

    @field_validator("groq_daily_budget_soft_cap")
    @classmethod
    def _validate_groq_daily_soft_cap(cls, value: int) -> int:
        if value < 0:
            raise ValueError("GROQ_DAILY_BUDGET_SOFT_CAP must be >= 0")
        return value

    @model_validator(mode="after")
    def _validate_budget_limits(self) -> "Settings":
        if self.groq_daily_budget_soft_cap > self.groq_daily_request_limit:
            raise ValueError("GROQ_DAILY_BUDGET_SOFT_CAP must be <= GROQ_DAILY_REQUEST_LIMIT")
        return self

    @property
    def has_supabase_sdk(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key)

    @property
    def has_postgres_url(self) -> bool:
        return bool(self.supabase_db_url)

    @property
    def has_db(self) -> bool:
        return self.has_supabase_sdk or self.has_postgres_url

    @property
    def has_ai(self) -> bool:
        return bool(self.groq_api_key)


def _determine_mode(has_db: bool, has_ai: bool) -> RuntimeMode:
    if not has_db:
        return RuntimeMode.CRAWL_ONLY
    if has_ai:
        return RuntimeMode.FULL
    return RuntimeMode.DB_ONLY


def _validate_partial_supabase_sdk(supabase_url: str | None, supabase_anon_key: str | None) -> None:
    if bool(supabase_url) ^ bool(supabase_anon_key):
        raise ConfigError(
            "SUPABASE_URL and SUPABASE_ANON_KEY must both be set for SDK writes, or both be omitted."
        )


def load_settings() -> Settings:
    raw_values: dict[str, str | None] = {
        "SUPABASE_URL": os.getenv("SUPABASE_URL"),
        "SUPABASE_ANON_KEY": os.getenv("SUPABASE_ANON_KEY"),
        "SUPABASE_DB_URL": os.getenv("SUPABASE_DB_URL"),
        "GROQ_API_KEY": os.getenv("GROQ_API_KEY"),
        "GROQ_MODEL": os.getenv("GROQ_MODEL", "groq/compound-mini"),
        "GROQ_RPM_LIMIT": os.getenv("GROQ_RPM_LIMIT", "30"),
        "GROQ_DAILY_REQUEST_LIMIT": os.getenv("GROQ_DAILY_REQUEST_LIMIT", "250"),
        "GROQ_DAILY_BUDGET_SOFT_CAP": os.getenv("GROQ_DAILY_BUDGET_SOFT_CAP", "200"),
        "OCR_ENABLED": os.getenv("OCR_ENABLED", "true"),
        "RESEND_API_KEY": os.getenv("RESEND_API_KEY"),
        "ALERT_FROM_EMAIL": os.getenv("ALERT_FROM_EMAIL"),
        "ALERT_REPLY_TO": os.getenv("ALERT_REPLY_TO"),
        "EMBEDDING_DIM": os.getenv("EMBEDDING_DIM", "768"),
        "HTTP_TIMEOUT_SECONDS": os.getenv("HTTP_TIMEOUT_SECONDS", "20"),
        "HTTP_MAX_RETRIES": os.getenv("HTTP_MAX_RETRIES", "3"),
        "CRAWL_DELAY_SECONDS": os.getenv("CRAWL_DELAY_SECONDS", "5"),
        "CRAWL_JITTER_RATIO": os.getenv("CRAWL_JITTER_RATIO", "0.2"),
        "USER_AGENT": os.getenv("USER_AGENT", "PakGov-Jobs-AI/1.0"),
        "LOG_LEVEL": os.getenv("LOG_LEVEL", "INFO"),
        "COLLECTOR_MAX_DETAIL_FETCH_PER_RUN": os.getenv("COLLECTOR_MAX_DETAIL_FETCH_PER_RUN", "5000"),
    }

    _validate_partial_supabase_sdk(raw_values["SUPABASE_URL"], raw_values["SUPABASE_ANON_KEY"])

    has_db = bool(raw_values["SUPABASE_DB_URL"]) or (
        bool(raw_values["SUPABASE_URL"]) and bool(raw_values["SUPABASE_ANON_KEY"])
    )
    has_ai = bool(raw_values["GROQ_API_KEY"])
    mode = _determine_mode(has_db=has_db, has_ai=has_ai)

    try:
        return Settings(
            supabase_url=raw_values["SUPABASE_URL"],
            supabase_anon_key=raw_values["SUPABASE_ANON_KEY"],
            supabase_db_url=raw_values["SUPABASE_DB_URL"],
            groq_api_key=raw_values["GROQ_API_KEY"],
            groq_model=raw_values["GROQ_MODEL"],
            groq_rpm_limit=raw_values["GROQ_RPM_LIMIT"],
            groq_daily_request_limit=raw_values["GROQ_DAILY_REQUEST_LIMIT"],
            groq_daily_budget_soft_cap=raw_values["GROQ_DAILY_BUDGET_SOFT_CAP"],
            ocr_enabled=raw_values["OCR_ENABLED"],
            resend_api_key=raw_values["RESEND_API_KEY"],
            alert_from_email=raw_values["ALERT_FROM_EMAIL"],
            alert_reply_to=raw_values["ALERT_REPLY_TO"],
            embedding_dim=raw_values["EMBEDDING_DIM"],
            http_timeout_seconds=raw_values["HTTP_TIMEOUT_SECONDS"],
            http_max_retries=raw_values["HTTP_MAX_RETRIES"],
            crawl_delay_seconds=raw_values["CRAWL_DELAY_SECONDS"],
            crawl_jitter_ratio=raw_values["CRAWL_JITTER_RATIO"],
            user_agent=raw_values["USER_AGENT"],
            log_level=raw_values["LOG_LEVEL"],
            collector_max_detail_fetch_per_run=raw_values["COLLECTOR_MAX_DETAIL_FETCH_PER_RUN"],
            mode=mode,
            env_file_exists=ENV_FILE.exists(),
        )
    except ValidationError as exc:
        raise ConfigError(f"Invalid environment configuration: {exc}") from exc


settings = load_settings()


def refresh_settings() -> Settings:
    """Reload environment configuration and return a refreshed settings object."""
    global settings
    settings = load_settings()
    return settings


def get_logger(name: str) -> logging.Logger:
    """Return a configured logger that writes to logs/app.log and logs/crawling_errors.log."""
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    if not getattr(root, "_pakgov_logging_configured", False):
        root.setLevel(settings.log_level)
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )

        app_handler = logging.FileHandler(log_dir / "app.log")
        app_handler.setLevel(settings.log_level)
        app_handler.setFormatter(formatter)

        error_handler = logging.FileHandler(log_dir / "crawling_errors.log")
        error_handler.setLevel(logging.ERROR)
        error_handler.setFormatter(formatter)

        stream_handler = logging.StreamHandler()
        stream_handler.setLevel(settings.log_level)
        stream_handler.setFormatter(formatter)

        root.addHandler(app_handler)
        root.addHandler(error_handler)
        root.addHandler(stream_handler)
        root._pakgov_logging_configured = True

    return logging.getLogger(name)
