import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from processor.text_cleaner import clean_html_to_text, detect_language_hint, truncate_for_llm


def test_clean_html_to_text_removes_script_style_nav_and_collapses_whitespace() -> None:
    html = """
    <html>
      <head>
        <style>body { color: red; }</style>
        <script>console.log("ignore me")</script>
      </head>
      <body>
        <nav>Home Jobs Contact</nav>
        <div>
          Government of Punjab
          <p>Assistant Director    IT</p>
        </div>
      </body>
    </html>
    """

    cleaned = clean_html_to_text(html)

    assert "console.log" not in cleaned
    assert "color: red" not in cleaned
    assert "Home Jobs Contact" not in cleaned
    assert cleaned == "Government of Punjab Assistant Director IT"


def test_truncate_for_llm_enforces_limit() -> None:
    text = "alpha beta gamma delta epsilon"
    truncated = truncate_for_llm(text, max_chars=16)

    assert len(truncated) <= 16
    assert truncated == "alpha beta gamma"


def test_detect_language_hint_urdu_vs_english() -> None:
    assert detect_language_hint("Applications are invited for Inspector post.") == "en"
    assert detect_language_hint("درخواستیں مطلوب ہیں۔ محکمہ تعلیم پنجاب") == "ur"
