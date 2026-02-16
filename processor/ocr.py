from __future__ import annotations

import io

try:
    import pytesseract
except Exception:  # pragma: no cover - optional dependency
    pytesseract = None  # type: ignore[assignment]

try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency
    Image = None  # type: ignore[assignment]


class OCREngineUnavailable(RuntimeError):
    """Raised when Tesseract OCR is not installed or not usable."""


def is_tesseract_available() -> bool:
    if pytesseract is None or Image is None:
        return False
    try:
        _ = pytesseract.get_tesseract_version()  # type: ignore[union-attr]
        return True
    except Exception:
        return False


def ensure_tesseract_available() -> None:
    if is_tesseract_available():
        return
    raise OCREngineUnavailable(
        "Tesseract OCR is unavailable. Install the `tesseract` system binary and ensure it is on PATH. "
        "Python packages `pytesseract` and `Pillow` are also required."
    )


def extract_text_from_image_bytes(image_bytes: bytes) -> str:
    ensure_tesseract_available()
    assert Image is not None
    assert pytesseract is not None

    with Image.open(io.BytesIO(image_bytes)) as image:
        extracted = pytesseract.image_to_string(image)  # type: ignore[union-attr]
    return extracted.strip()

