from __future__ import annotations

from datetime import date, datetime
from html import escape
from typing import Any, Mapping, Sequence


def _safe_text(value: Any, fallback: str = "N/A") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text or fallback


def _format_deadline(value: Any) -> str:
    if value in (None, ""):
        return "N/A"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = str(value).strip()
    return text or "N/A"


def _job_rows_html(jobs: Sequence[Mapping[str, Any]], *, top_n: int) -> list[str]:
    rows: list[str] = []
    for index, job in enumerate(jobs[: max(1, top_n)], start=1):
        title = _safe_text(job.get("title"), "Untitled role")
        ministry = _safe_text(job.get("ministry_department"), "N/A")
        city = _safe_text(job.get("city"), "N/A")
        deadline = _format_deadline(job.get("deadline"))
        link = _safe_text(job.get("source_link"), "")
        escaped_link = escape(link)
        rows.append(
            (
                "<tr>"
                f"<td style='padding:10px 0;border-bottom:1px solid #e2e8f0;'>"
                f"<div style='font-weight:600;color:#0f172a'>{index}. {escape(title)}</div>"
                f"<div style='font-size:14px;color:#334155;'>Ministry: {escape(ministry)}</div>"
                f"<div style='font-size:14px;color:#334155;'>City: {escape(city)}</div>"
                f"<div style='font-size:14px;color:#334155;'>Deadline: {escape(deadline)}</div>"
                f"<div style='font-size:14px;margin-top:4px;'><a href='{escaped_link}' "
                "style='color:#0369a1;text-decoration:none;word-break:break-word;'>View job posting</a></div>"
                "</td>"
                "</tr>"
            )
        )
    return rows


def _job_rows_text(jobs: Sequence[Mapping[str, Any]], *, top_n: int) -> list[str]:
    rows: list[str] = []
    for index, job in enumerate(jobs[: max(1, top_n)], start=1):
        title = _safe_text(job.get("title"), "Untitled role")
        ministry = _safe_text(job.get("ministry_department"), "N/A")
        city = _safe_text(job.get("city"), "N/A")
        deadline = _format_deadline(job.get("deadline"))
        link = _safe_text(job.get("source_link"), "")
        rows.append(
            "\n".join(
                [
                    f"{index}. {title}",
                    f"   Ministry: {ministry}",
                    f"   City: {city}",
                    f"   Deadline: {deadline}",
                    f"   Link: {link}",
                ]
            )
        )
    return rows


def render_new_jobs_email(
    *,
    saved_search_name: str,
    jobs: Sequence[Mapping[str, Any]],
    top_n: int = 10,
) -> tuple[str, str]:
    """Render HTML and plain-text alert content for saved-search matches."""
    capped_jobs = list(jobs[: max(1, top_n)])
    total_count = len(jobs)
    heading = f"New jobs matching your saved search: {saved_search_name}"

    html_rows = _job_rows_html(capped_jobs, top_n=top_n)
    text_rows = _job_rows_text(capped_jobs, top_n=top_n)

    html = "\n".join(
        [
            "<!doctype html>",
            "<html>",
            "<body style='margin:0;padding:0;background:#f8fafc;font-family:Arial,sans-serif;'>",
            "<table role='presentation' width='100%' cellspacing='0' cellpadding='0' style='padding:16px;'>",
            "<tr><td align='center'>",
            "<table role='presentation' width='100%' cellspacing='0' cellpadding='0' "
            "style='max-width:640px;background:#ffffff;border-radius:10px;padding:20px;'>",
            f"<tr><td><h2 style='margin:0 0 8px 0;color:#0f172a;font-size:20px;'>{escape(heading)}</h2></td></tr>",
            "<tr><td style='font-size:14px;color:#475569;padding-bottom:12px;'>"
            f"Showing {len(capped_jobs)} of {total_count} new matching jobs.</td></tr>",
            "<tr><td>",
            "<table role='presentation' width='100%' cellspacing='0' cellpadding='0'>",
            *html_rows,
            "</table>",
            "</td></tr>",
            "<tr><td style='padding-top:14px;font-size:12px;color:#64748b;'>"
            "You are receiving this alert because notifications are enabled for this saved search."
            "</td></tr>",
            "</table>",
            "</td></tr>",
            "</table>",
            "</body>",
            "</html>",
        ]
    )

    text = "\n".join(
        [
            heading,
            "",
            f"Showing {len(capped_jobs)} of {total_count} new matching jobs.",
            "",
            *text_rows,
            "",
            "You are receiving this alert because notifications are enabled for this saved search.",
        ]
    )

    return html, text


def render_daily_digest(
    *,
    sections: Sequence[Mapping[str, Any]],
    top_n_per_search: int = 10,
) -> tuple[str, str]:
    """Render one daily digest email containing multiple saved-search sections."""
    html_sections: list[str] = []
    text_sections: list[str] = []

    for section in sections:
        search_name = _safe_text(section.get("saved_search_name"), "Saved search")
        jobs_value = section.get("jobs")
        jobs = jobs_value if isinstance(jobs_value, (list, tuple)) else []
        job_rows_html = _job_rows_html(jobs, top_n=top_n_per_search)
        job_rows_text = _job_rows_text(jobs, top_n=top_n_per_search)

        html_sections.extend(
            [
                (
                    "<tr><td style='padding-top:14px;'>"
                    f"<h3 style='margin:0 0 8px 0;font-size:17px;color:#0f172a;'>{escape(search_name)}</h3>"
                    f"<div style='font-size:13px;color:#475569;padding-bottom:6px;'>"
                    f"Showing {len(job_rows_text)} of {len(jobs)} new matches.</div>"
                    "</td></tr>"
                ),
                "<tr><td><table role='presentation' width='100%' cellspacing='0' cellpadding='0'>",
                *job_rows_html,
                "</table></td></tr>",
            ]
        )

        text_sections.extend(
            [
                f"Saved search: {search_name}",
                f"Showing {len(job_rows_text)} of {len(jobs)} new matches.",
                *job_rows_text,
                "",
            ]
        )

    html = "\n".join(
        [
            "<!doctype html>",
            "<html>",
            "<body style='margin:0;padding:0;background:#f8fafc;font-family:Arial,sans-serif;'>",
            "<table role='presentation' width='100%' cellspacing='0' cellpadding='0' style='padding:16px;'>",
            "<tr><td align='center'>",
            "<table role='presentation' width='100%' cellspacing='0' cellpadding='0' "
            "style='max-width:640px;background:#ffffff;border-radius:10px;padding:20px;'>",
            "<tr><td><h2 style='margin:0 0 8px 0;color:#0f172a;font-size:20px;'>Your daily jobs digest</h2></td></tr>",
            "<tr><td style='font-size:14px;color:#475569;'>"
            f"{len(sections)} saved searches have new matching jobs.</td></tr>",
            *html_sections,
            "<tr><td style='padding-top:14px;font-size:12px;color:#64748b;'>"
            "You are receiving this digest because daily notifications are enabled for one or more saved searches."
            "</td></tr>",
            "</table>",
            "</td></tr>",
            "</table>",
            "</body>",
            "</html>",
        ]
    )

    text = "\n".join(
        [
            "Your daily jobs digest",
            "",
            f"{len(sections)} saved searches have new matching jobs.",
            "",
            *text_sections,
            "You are receiving this digest because daily notifications are enabled for one or more saved searches.",
        ]
    )

    return html, text
