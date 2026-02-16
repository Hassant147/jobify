from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import processor.ai_processor as ai_processor_module
from core.models import ContentType, JobCandidate, SourceType
from processor.ai_processor import AIProcessor


class _FakePage:
    def extract_text(self) -> str:
        return "Government vacancy BPS-17 apply before deadline."


class _FakePdfReader:
    def __init__(self, stream) -> None:  # noqa: ANN001
        _ = stream
        self.pages = [_FakePage()]


class _FakeGroqClient:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:  # noqa: ARG002
        self.prompts.append(user_prompt)
        return (
            '{"title":"Assistant Director","ministry_department":"Demo Department",'
            '"raw_text":"Government vacancy BPS-17 apply before deadline."}'
        )


def test_pdf_text_extraction_uses_pypdf_and_proceeds_to_groq(monkeypatch) -> None:
    groq = _FakeGroqClient()
    processor = AIProcessor(llm_client=groq, model_name="groq/compound-mini")

    monkeypatch.setattr(ai_processor_module, "PdfReader", _FakePdfReader)
    monkeypatch.setattr(
        processor,
        "_download_media_with_retries",
        lambda url: (b"%PDF-1.4 mock", "application/pdf"),  # noqa: ARG005
    )

    candidate = JobCandidate(
        source_link="https://example.com/newspaper/ad-2.pdf",
        source_type=SourceType.NEWSPAPER_IMAGE,
        content_type=ContentType.PDF,
        media_url="https://example.com/newspaper/ad-2.pdf",
        raw_source="newspaper=Demo | edition_url=https://example.com/edition | media_url=https://example.com/newspaper/ad-2.pdf",
    )

    record = processor.process_candidate(candidate)

    assert record.extraction_error is False
    assert record.title == "Assistant Director"
    assert record.source_link == candidate.source_link
    assert len(groq.prompts) == 1
    assert "BPS-17" in groq.prompts[0]

