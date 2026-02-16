from __future__ import annotations

import time
from typing import Any, Sequence

import resend

from core.config import get_logger, settings

logger = get_logger("alerts.emailer")


class EmailConfigurationError(RuntimeError):
    """Raised when alert-email environment configuration is missing."""


def _normalize_recipients(to: str | Sequence[str]) -> list[str]:
    if isinstance(to, str):
        values = [to]
    else:
        values = list(to)

    recipients: list[str] = []
    for value in values:
        email = str(value).strip()
        if email:
            recipients.append(email)
    if not recipients:
        raise ValueError("At least one recipient email address is required.")
    return recipients


def _require_alert_email_config() -> tuple[str, str, str | None]:
    api_key = (settings.resend_api_key or "").strip()
    from_email = (settings.alert_from_email or "").strip()
    reply_to = (settings.alert_reply_to or "").strip() or None

    if not api_key:
        raise EmailConfigurationError(
            "RESEND_API_KEY is not set. Configure RESEND_API_KEY before running alert emails."
        )
    if not from_email:
        raise EmailConfigurationError(
            "ALERT_FROM_EMAIL is not set. Configure ALERT_FROM_EMAIL before running alert emails."
        )
    return api_key, from_email, reply_to


def send_email(
    to: str | Sequence[str],
    subject: str,
    html: str,
    text: str | None = None,
) -> dict[str, Any]:
    """Send an email via Resend with retry and exponential backoff."""
    recipients = _normalize_recipients(to)
    api_key, from_email, reply_to = _require_alert_email_config()

    resend.api_key = api_key
    payload: dict[str, Any] = {
        "from": from_email,
        "to": recipients,
        "subject": subject,
        "html": html,
    }
    if text:
        payload["text"] = text
    if reply_to:
        payload["reply_to"] = reply_to

    attempts = max(1, settings.http_max_retries + 1)
    for attempt in range(1, attempts + 1):
        try:
            response = resend.Emails.send(payload)
            result = dict(response) if isinstance(response, dict) else {"response": response}
            logger.info(
                "Alert email sent | to=%s | subject=%s | attempt=%s/%s",
                ",".join(recipients),
                subject,
                attempt,
                attempts,
            )
            return result
        except Exception as exc:
            if attempt >= attempts:
                logger.exception(
                    "Alert email failed after retries | to=%s | subject=%s",
                    ",".join(recipients),
                    subject,
                )
                raise

            wait_seconds = 2 ** (attempt - 1)
            logger.warning(
                "Retrying alert email | attempt=%s/%s | wait=%.2fs | to=%s | error=%s",
                attempt,
                attempts,
                wait_seconds,
                ",".join(recipients),
                exc,
            )
            time.sleep(wait_seconds)

    raise RuntimeError("Unexpected send_email fallthrough.")
