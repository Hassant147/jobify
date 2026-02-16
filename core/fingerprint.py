from __future__ import annotations

import hashlib
import re


_WHITESPACE = re.compile(r"\s+")


def _normalize(value: str | None) -> str:
    if value is None:
        return ""
    cleaned = _WHITESPACE.sub(" ", value.strip().lower())
    return cleaned


def compute_job_fingerprint(
    *,
    title: str | None,
    ministry_department: str | None,
    deadline: str | None,
    city: str | None,
) -> str:
    material = "|".join(
        [
            _normalize(title),
            _normalize(ministry_department),
            _normalize(deadline),
            _normalize(city),
        ]
    )
    return hashlib.sha1(material.encode("utf-8")).hexdigest()
