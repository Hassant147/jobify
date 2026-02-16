#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -f ".venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source ".venv/bin/activate"
fi

if command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  PYTHON_BIN="python3"
fi

if [[ -n "${SUPABASE_DB_URL:-}" ]]; then
  "$PYTHON_BIN" database/migrations.py
else
  echo "SUPABASE_DB_URL is not set; skipping database migrations."
fi

"$PYTHON_BIN" alerts/run_alerts.py "$@"
