from __future__ import annotations

import json

from core.models import ContentType, JobCandidate

REQUIRED_JOB_KEYS = [
    "title",
    "ministry_department",
    "bps_scale",
    "city",
    "deadline",
    "education_required",
    "experience_years",
    "source_link",
    "source_type",
    "raw_text",
    "language",
    "embedding",
]

EXTRACTION_SYSTEM_PROMPT = """
You extract Pakistani government job ads and return ONE strict JSON object.

Hard rules:
1) Return JSON only. No markdown, no prose, no code fences.
2) Include every required key exactly once.
3) Required keys are: {required_keys}
4) Use null when unknown. Do not invent values.
5) deadline must be YYYY-MM-DD where possible; otherwise null.
6) If source content is Urdu, translate ONLY title and ministry_department to English.
7) Keep raw_text in the original language and preserve as much ad text as possible.
8) source_link and source_type must match the provided source metadata.
""".strip().format(required_keys=", ".join(REQUIRED_JOB_KEYS))

STRICT_JSON_RETRY_SUFFIX = (
    "FINAL WARNING: respond with a single valid JSON object only. "
    "No explanation text before or after the JSON."
)


def _json_key_contract() -> str:
    contract = {key: "<value or null>" for key in REQUIRED_JOB_KEYS}
    return json.dumps(contract, ensure_ascii=True)


def build_user_prompt(candidate: JobCandidate, strict_json_only: bool = False) -> str:
    if candidate.content_type == ContentType.IMAGE:
        mode_hint = "IMAGE"
    elif candidate.content_type == ContentType.PDF:
        mode_hint = "PDF"
    else:
        mode_hint = "TEXT"
    lines = [
        f"Input mode: {mode_hint}",
        f"source_link: {candidate.source_link}",
        f"source_type: {candidate.source_type.value}",
        f"title_hint: {candidate.title_hint or ''}",
        f"ministry_hint: {candidate.ministry_hint or ''}",
        f"language_hint: {candidate.language_hint or ''}",
        "",
        "JSON key contract:",
        _json_key_contract(),
        "",
    ]

    if candidate.content_type == ContentType.TEXT:
        lines.extend(
            [
                "Raw text input:",
                candidate.raw_text or "",
            ]
        )
    elif candidate.content_type == ContentType.IMAGE:
        lines.extend(
            [
                "Image URL candidates:",
                json.dumps(candidate.image_urls or [], ensure_ascii=True),
                "Optional OCR hint text:",
                candidate.raw_text or "",
            ]
        )
    else:
        lines.extend(
            [
                "PDF source URL:",
                candidate.media_url or candidate.source_link,
                "Extracted text input:",
                candidate.raw_text or "",
            ]
        )

    if strict_json_only:
        lines.extend(["", STRICT_JSON_RETRY_SUFFIX])

    return "\n".join(lines)
