import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import ContentType, JobCandidate, SourceType
from processor.ai_processor import AIProcessor
from processor.prompts import STRICT_JSON_RETRY_SUFFIX


class _FakeGroqClient:
    def __init__(self) -> None:
        self.user_prompts: list[str] = []

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        self.user_prompts.append(user_prompt)
        return "this is not valid json"


def test_invalid_json_triggers_retry_then_fallback() -> None:
    groq_client = _FakeGroqClient()
    processor = AIProcessor(llm_client=groq_client, model_name="groq/compound-mini")
    candidate = JobCandidate(
        source_link="https://example.gov.pk/job/123",
        source_type=SourceType.OFFICIAL_WEBSITE,
        content_type=ContentType.TEXT,
        raw_text="Vacancy details here",
        title_hint="Assistant Director",
    )

    record = processor.process_candidate(candidate)

    assert len(groq_client.user_prompts) == 2
    assert STRICT_JSON_RETRY_SUFFIX not in groq_client.user_prompts[0]
    assert STRICT_JSON_RETRY_SUFFIX in groq_client.user_prompts[1]
    assert record.extraction_error is True
    assert record.source_link == candidate.source_link
    assert record.raw_text == "this is not valid json"
