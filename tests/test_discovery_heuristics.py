from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from discovery.heuristics import assess_page, classify_category


def test_jobs_page_scores_high_and_is_candidate() -> None:
    url = "https://www.fpsc.gov.pk/jobs/advertisement-2026"
    html = """
    <html>
      <head><title>FPSC Jobs Advertisement</title></head>
      <body>
        <h1>Vacancies announced</h1>
        <p>Apply online before deadline. BPS positions are open.</p>
      </body>
    </html>
    """

    result = assess_page(url=url, html=html, title="FPSC Jobs Advertisement")

    assert result.is_jobs_candidate is True
    assert result.confidence_score >= 0.45
    assert result.kind in {"psc_listings", "careers_page", "jobs_portal"}
    assert result.category == "official_gov_domain"


def test_tender_page_scores_low_and_not_candidate() -> None:
    url = "https://www.example.gov.pk/tenders/latest"
    html = """
    <html>
      <head><title>Procurement Tenders</title></head>
      <body>
        <p>Request for quotation (RFQ) and procurement notices.</p>
      </body>
    </html>
    """

    result = assess_page(url=url, html=html, title="Procurement Tenders")

    assert result.kind == "tenders"
    assert result.is_jobs_candidate is False
    assert result.confidence_score < 0.45


def test_category_classification_covers_core_types() -> None:
    assert classify_category("https://www.ppsc.gop.pk/") == "official_gov_domain"
    assert classify_category("https://www.ogdcl.com/careers") == "official_company"
    assert classify_category("https://paperpk.com/jobs") == "aggregator"
    assert classify_category("https://example.org/opportunities") == "unknown"
