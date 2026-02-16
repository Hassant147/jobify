from __future__ import annotations

import io
import json
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import requests

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - optional dependency
    PdfReader = None  # type: ignore[assignment]

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.config import get_logger, settings
from core.models import ContentType, JobCandidate, JobRecord, SourceType
from processor.llm_client import (
    GroqBudgetHardCapExceeded,
    GroqBudgetSoftCapExceeded,
    GroqClientError,
    GroqLLMClient,
)
from processor.ocr import OCREngineUnavailable, extract_text_from_image_bytes, is_tesseract_available
from processor.prompts import EXTRACTION_SYSTEM_PROMPT, build_user_prompt
from processor.text_cleaner import clean_html_to_text, detect_language_hint, truncate_for_llm

PDF_TEXT_PAGE_LIMIT = 5


class _MediaExtractionUnavailable(RuntimeError):
    """Raised when a media candidate cannot be converted to usable text."""


class AIProcessor:
    """Groq-based extraction pipeline with strict JSON retry and safe fallback."""

    def __init__(
        self,
        model_name: str | None = None,
        llm_client: GroqLLMClient | None = None,
        *,
        propagate_budget_exceptions: bool = False,
    ) -> None:
        self.logger = get_logger("processor.ai_processor")
        self.model_name = model_name or settings.groq_model
        self.timeout_seconds = settings.http_timeout_seconds
        self.max_retries = settings.http_max_retries
        self._llm_client = llm_client
        self.propagate_budget_exceptions = bool(propagate_budget_exceptions)

        if self._llm_client is None and settings.has_ai:
            try:
                self._llm_client = GroqLLMClient(model_name=self.model_name)
                self.logger.info("Groq client initialized | model=%s", self.model_name)
            except Exception:
                self.logger.exception("Failed to initialize Groq client; AI extraction disabled")
                self._llm_client = None

    def process_candidate(self, candidate: JobCandidate) -> JobRecord:
        """Process one candidate using Groq and return a normalized JobRecord."""
        prepared_candidate = self._prepare_candidate(candidate)
        self.logger.info(
            "Processing candidate | model=%s | content_type=%s | source_type=%s | source_link=%s",
            self.model_name,
            prepared_candidate.content_type.value,
            prepared_candidate.source_type.value,
            prepared_candidate.source_link,
        )
        if self._llm_client is None:
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)

        try:
            first_response = self._generate_candidate_response(prepared_candidate, strict_json_only=False)
            parsed = self._parse_json_payload(first_response)

            if parsed is None:
                self.logger.warning(
                    "Invalid JSON from Groq; retrying once with strict JSON guard | source_link=%s",
                    prepared_candidate.source_link,
                )
                retry_response = self._generate_candidate_response(prepared_candidate, strict_json_only=True)
                parsed = self._parse_json_payload(retry_response)

                if parsed is None:
                    return JobRecord.minimal_from_candidate(
                        prepared_candidate,
                        extraction_error=True,
                        raw_text=retry_response or first_response or prepared_candidate.raw_text,
                    )

            record = self._to_job_record(prepared_candidate, parsed)
            self.logger.info(
                "Extraction complete | model=%s | content_type=%s | title=%s | ministry=%s | deadline=%s",
                self.model_name,
                prepared_candidate.content_type.value,
                record.title,
                record.ministry_department,
                record.deadline,
            )
            return record
        except (GroqBudgetSoftCapExceeded, GroqBudgetHardCapExceeded) as exc:
            self.logger.warning(
                "Groq budget guard blocked extraction; using fallback record | source_link=%s | reason=%s",
                prepared_candidate.source_link,
                exc,
            )
            if self.propagate_budget_exceptions:
                raise
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)
        except OCREngineUnavailable as exc:
            self.logger.warning(
                "OCR engine unavailable; using fallback record | source_link=%s | reason=%s",
                prepared_candidate.source_link,
                exc,
            )
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)
        except _MediaExtractionUnavailable as exc:
            self.logger.warning(
                "Media extraction unavailable; using fallback record | source_link=%s | reason=%s",
                prepared_candidate.source_link,
                exc,
            )
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)
        except GroqClientError as exc:
            self.logger.error(
                "Groq extraction failed; using fallback record | source_link=%s | reason=%s",
                prepared_candidate.source_link,
                exc,
            )
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)
        except Exception:
            self.logger.exception(
                "AI processing failed; using fallback record | source_link=%s",
                prepared_candidate.source_link,
            )
            return JobRecord.minimal_from_candidate(prepared_candidate, extraction_error=True)

    def _prepare_candidate(self, candidate: JobCandidate) -> JobCandidate:
        raw_input = candidate.raw_text or ""
        if candidate.content_type == ContentType.TEXT:
            cleaned = clean_html_to_text(raw_input) if raw_input else ""
            truncated = truncate_for_llm(cleaned, max_chars=12000)
        else:
            truncated = truncate_for_llm(raw_input, max_chars=12000) if raw_input else ""

        language_hint = candidate.language_hint or detect_language_hint(truncated or raw_input)

        updated_raw_text: str | None = None
        if truncated:
            updated_raw_text = truncated
        elif raw_input:
            updated_raw_text = truncate_for_llm(raw_input, max_chars=12000)

        return candidate.model_copy(
            update={
                "raw_text": updated_raw_text,
                "language_hint": language_hint,
            }
        )

    def _generate_candidate_response(self, candidate: JobCandidate, strict_json_only: bool) -> str:
        if candidate.content_type == ContentType.IMAGE:
            return self._generate_from_image(candidate, strict_json_only)
        if candidate.content_type == ContentType.PDF:
            return self._generate_from_pdf(candidate, strict_json_only)
        return self._generate_from_text(candidate, strict_json_only)

    def _generate_from_text(self, candidate: JobCandidate, strict_json_only: bool) -> str:
        user_prompt = build_user_prompt(candidate, strict_json_only=strict_json_only)
        return self._call_groq(user_prompt=user_prompt)

    def _generate_from_image(self, candidate: JobCandidate, strict_json_only: bool) -> str:
        ocr_text = self._extract_text_from_image_candidate(candidate)
        if not ocr_text:
            raise _MediaExtractionUnavailable("image OCR text unavailable")

        text_candidate = candidate.model_copy(
            update={
                "content_type": ContentType.TEXT,
                "raw_text": truncate_for_llm(ocr_text, max_chars=12000),
                "language_hint": candidate.language_hint or detect_language_hint(ocr_text),
            }
        )
        user_prompt = build_user_prompt(text_candidate, strict_json_only=strict_json_only)
        return self._call_groq(user_prompt=user_prompt)

    def _generate_from_pdf(self, candidate: JobCandidate, strict_json_only: bool) -> str:
        extracted_text = self._extract_text_from_pdf_candidate(candidate)
        if not extracted_text:
            raise _MediaExtractionUnavailable("pdf text extraction unavailable")

        text_candidate = candidate.model_copy(
            update={
                "content_type": ContentType.TEXT,
                "raw_text": truncate_for_llm(extracted_text, max_chars=12000),
                "language_hint": candidate.language_hint or detect_language_hint(extracted_text),
            }
        )
        user_prompt = build_user_prompt(text_candidate, strict_json_only=strict_json_only)
        return self._call_groq(user_prompt=user_prompt)

    def _call_groq(self, user_prompt: str) -> str:
        if self._llm_client is None:
            raise GroqClientError("Groq client is not initialized")
        return self._llm_client.generate_json(
            system_prompt=EXTRACTION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )

    def _extract_text_from_image_candidate(self, candidate: JobCandidate) -> str | None:
        if not settings.ocr_enabled:
            self.logger.warning("OCR is disabled via OCR_ENABLED=false")
            return None
        if not is_tesseract_available():
            raise OCREngineUnavailable(
                "Tesseract OCR is unavailable. Install the `tesseract` binary and ensure it is on PATH."
            )

        urls = self._candidate_media_urls(candidate)
        for url in urls:
            payload = self._download_media_with_retries(url)
            if payload is None:
                continue
            media_bytes, _mime_type = payload
            try:
                extracted = extract_text_from_image_bytes(media_bytes)
            except OCREngineUnavailable:
                raise
            except Exception:
                self.logger.exception("Image OCR failed | url=%s", url)
                continue

            cleaned = extracted.strip()
            if cleaned:
                return cleaned

        return None

    def _extract_text_from_pdf_candidate(self, candidate: JobCandidate) -> str | None:
        media_url = candidate.media_url or candidate.source_link
        payload = self._download_media_with_retries(media_url)
        if payload is None:
            return None

        media_bytes, _mime_type = payload
        extracted = self._extract_text_from_pdf_bytes(media_bytes)
        if extracted:
            return extracted

        # Optional OCR fallback for rendered PDF pages is intentionally skipped unless rendering deps are added.
        if not settings.ocr_enabled:
            self.logger.warning("OCR disabled; skipping PDF OCR fallback | source_link=%s", candidate.source_link)
            return None
        if not is_tesseract_available():
            raise OCREngineUnavailable(
                "PDF OCR fallback requested but Tesseract is unavailable. Install `tesseract` and retry."
            )
        self.logger.warning("PDF has no extractable text and rendering fallback is not configured")
        return None

    def _extract_text_from_pdf_bytes(self, pdf_bytes: bytes) -> str | None:
        if PdfReader is None:
            self.logger.warning("pypdf unavailable; cannot extract PDF text")
            return None

        try:
            reader = PdfReader(io.BytesIO(pdf_bytes))
        except Exception:
            self.logger.exception("Failed to parse PDF bytes with pypdf")
            return None

        extracted_pages: list[str] = []
        for page in reader.pages[:PDF_TEXT_PAGE_LIMIT]:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            text = text.strip()
            if text:
                extracted_pages.append(text)

        if not extracted_pages:
            return None
        return "\n".join(extracted_pages)

    def _candidate_media_urls(self, candidate: JobCandidate) -> list[str]:
        ordered: list[str] = []
        if candidate.media_url:
            ordered.append(candidate.media_url)
        for url in candidate.image_urls or []:
            if url not in ordered:
                ordered.append(url)
        if candidate.source_link not in ordered:
            ordered.append(candidate.source_link)
        return [url for url in ordered if url]

    def _download_media_with_retries(self, url: str) -> tuple[bytes, str] | None:
        headers = {"User-Agent": settings.user_agent}

        for attempt in range(self.max_retries + 1):
            try:
                response = requests.get(url, timeout=self.timeout_seconds, headers=headers)
                response.raise_for_status()
                mime_type = response.headers.get("content-type", "application/octet-stream").split(";")[0].strip()
                return response.content, mime_type or "application/octet-stream"
            except requests.RequestException:
                if attempt >= self.max_retries:
                    self.logger.exception("Media download failed after retries | url=%s", url)
                    return None

                wait_seconds = (2**attempt) + random.uniform(0.0, 0.5)
                self.logger.warning(
                    "Retrying media download | url=%s | attempt=%s/%s | sleep=%.2fs",
                    url,
                    attempt + 1,
                    self.max_retries,
                    wait_seconds,
                )
                time.sleep(wait_seconds)

        return None

    def _parse_json_payload(self, text: str | None) -> dict[str, Any] | None:
        if not text:
            return None

        stripped = text.strip()
        code_block = re.search(r"```(?:json)?\s*(.*?)\s*```", stripped, flags=re.IGNORECASE | re.DOTALL)
        if code_block:
            stripped = code_block.group(1).strip()

        for candidate in (stripped, self._extract_json_object(stripped)):
            if not candidate:
                continue
            try:
                loaded = json.loads(candidate)
                if isinstance(loaded, dict):
                    return loaded
            except json.JSONDecodeError:
                continue

        return None

    def _extract_json_object(self, text: str) -> str | None:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        return text[start : end + 1]

    def _to_job_record(self, candidate: JobCandidate, payload: dict[str, Any]) -> JobRecord:
        source_type = candidate.source_type
        language_default = candidate.language_hint or (
            "ur" if source_type == SourceType.NEWSPAPER_IMAGE else "en"
        )

        raw_text = self._as_text(payload.get("raw_text"))
        if not raw_text:
            raw_text = candidate.raw_text or ""

        return JobRecord(
            title=self._as_text(payload.get("title")) or candidate.title_hint or "Unknown Title",
            ministry_department=self._as_text(payload.get("ministry_department")) or candidate.ministry_hint,
            bps_scale=self._as_text(payload.get("bps_scale")),
            city=self._as_text(payload.get("city")),
            deadline=self._normalize_deadline(payload.get("deadline")),
            education_required=self._as_text(payload.get("education_required")),
            experience_years=self._as_int(payload.get("experience_years")),
            source_link=candidate.source_link,
            source_type=source_type,
            raw_text=raw_text,
            language=self._as_text(payload.get("language")) or language_default,
            embedding=self._normalize_embedding(payload.get("embedding")),
            extraction_error=False,
            raw_source=self._candidate_raw_source(candidate),
        )

    def _candidate_raw_source(self, candidate: JobCandidate) -> str | None:
        if candidate.raw_source:
            return candidate.raw_source
        if candidate.provenance:
            return candidate.provenance
        if candidate.media_url:
            return candidate.media_url
        if candidate.content_type == ContentType.IMAGE:
            return "\n".join(candidate.image_urls or []) or None
        return candidate.raw_text

    def _normalize_deadline(self, value: Any) -> str | None:
        if value in (None, ""):
            return None
        candidate = str(value).strip()
        try:
            date.fromisoformat(candidate)
            return candidate
        except ValueError:
            return None

    def _normalize_embedding(self, value: Any) -> list[float] | None:
        if value is None:
            return None
        if not isinstance(value, list):
            return None

        embedding: list[float] = []
        for item in value:
            try:
                embedding.append(float(item))
            except (TypeError, ValueError):
                return None
        return embedding

    def _as_text(self, value: Any) -> str | None:
        if value in (None, ""):
            return None
        return str(value).strip() or None

    def _as_int(self, value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
