from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import processor.ai_processor as ai_processor_module
from core.models import ContentType, JobCandidate, SourceType
from processor.ai_processor import AIProcessor


class _FailIfCalledGroqClient:
    def generate_json(self, system_prompt: str, user_prompt: str) -> str:  # noqa: ARG002
        raise AssertionError("Groq should not be called when OCR engine is unavailable")


def test_image_candidate_falls_back_when_tesseract_missing(monkeypatch) -> None:
    monkeypatch.setattr(ai_processor_module, "is_tesseract_available", lambda: False)
    processor = AIProcessor(llm_client=_FailIfCalledGroqClient(), model_name="groq/compound-mini")

    candidate = JobCandidate(
        source_link="https://example.com/newspaper/ad-1.jpg",
        source_type=SourceType.NEWSPAPER_IMAGE,
        content_type=ContentType.IMAGE,
        media_url="https://example.com/newspaper/ad-1.jpg",
        image_urls=["https://example.com/newspaper/ad-1.jpg"],
        raw_source="newspaper=Demo | edition_url=https://example.com/edition | media_url=https://example.com/newspaper/ad-1.jpg",
    )

    record = processor.process_candidate(candidate)

    assert record.extraction_error is True
    assert record.source_link == candidate.source_link
    assert "newspaper=Demo" in (record.raw_source or "")

