import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.report_contract import EXPECTED_REPORT_FORMAT, format_work_report_template


def test_work_report_template_matches_expected_contract() -> None:
    expected = """WORK_REPORT:
1) Goal:
...
2) Files changed:
...
3) Commands executed:
...
4) Key decisions:
...
5) Error handling & retries:
...
6) Verification:
...
7) Next step suggestion:
...
"""

    assert EXPECTED_REPORT_FORMAT == expected
    assert format_work_report_template() == expected


def test_work_report_template_contains_all_required_sections_in_order() -> None:
    template = format_work_report_template()
    required_headers = [
        "WORK_REPORT:",
        "1) Goal:",
        "2) Files changed:",
        "3) Commands executed:",
        "4) Key decisions:",
        "5) Error handling & retries:",
        "6) Verification:",
        "7) Next step suggestion:",
    ]

    last_index = -1
    for header in required_headers:
        current_index = template.find(header)
        assert current_index != -1, f"Missing header: {header}"
        assert current_index > last_index, f"Out-of-order header: {header}"
        assert template.count(header) == 1, f"Header appears multiple times: {header}"
        last_index = current_index
