from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"

REQUIRED_ENV_VARS = [
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_DB_URL",
    "GROQ_API_KEY",
]


def _is_present(name: str) -> bool:
    return bool((os.getenv(name) or "").strip())


def main() -> int:
    load_dotenv(dotenv_path=ENV_FILE, override=False)

    missing = [name for name in REQUIRED_ENV_VARS if not _is_present(name)]
    if missing:
        print("ENV_VALIDATION: FAIL")
        print("MISSING_ENV:")
        for key in missing:
            print(f"- {key}")
        return 2

    print("ENV_VALIDATION: PASS")
    print("REQUIRED_ENV_OK:")
    for key in REQUIRED_ENV_VARS:
        print(f"- {key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
