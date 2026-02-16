from __future__ import annotations

import re

from bs4 import BeautifulSoup

_WHITESPACE_RE = re.compile(r"\s+")
_URDU_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_ENGLISH_CHAR_RE = re.compile(r"[A-Za-z]")


def _collapse_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def clean_html_to_text(html: str) -> str:
    """Normalize HTML into deterministic plain text for downstream AI prompts."""
    if not html:
        return ""

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav"]):
        tag.decompose()

    text = soup.get_text(separator=" ", strip=True)
    return _collapse_whitespace(text)


def truncate_for_llm(text: str, max_chars: int = 12000) -> str:
    """Bound text size for LLM calls while preserving deterministic output."""
    if not text:
        return ""

    normalized = _collapse_whitespace(text)
    if max_chars <= 0:
        return ""
    if len(normalized) <= max_chars:
        return normalized

    hard_slice = normalized[:max_chars]
    # If the cut lands at the end of input or a whitespace boundary, keep it as-is.
    if len(normalized) == max_chars or normalized[max_chars].isspace():
        return hard_slice.rstrip()

    truncated = hard_slice.rstrip()
    # Favor whole-word boundaries when possible.
    if " " not in truncated:
        return truncated
    return truncated.rsplit(" ", 1)[0].rstrip()


def detect_language_hint(text: str) -> str:
    """Return a lightweight language hint using Urdu-vs-English character counts."""
    if not text:
        return "en"

    urdu_count = len(_URDU_CHAR_RE.findall(text))
    english_count = len(_ENGLISH_CHAR_RE.findall(text))

    if urdu_count >= max(3, english_count):
        return "ur"
    return "en"
