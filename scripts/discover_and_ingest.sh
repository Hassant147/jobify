#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "ERROR: .venv/bin/python not found or not executable. Create the virtualenv first." >&2
  exit 1
fi

if [[ -f "$ROOT_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/.env"
  set +a
fi

REGISTRY_PATH="$ROOT_DIR/sources/sources.json"
MAX_DOMAINS="${DISCOVERY_MAX_DOMAINS:-40}"
MAX_PAGES_PER_DOMAIN="${DISCOVERY_MAX_PAGES_PER_DOMAIN:-30}"

echo "INFO: Running optional environment validation."
ENV_OK=true
if ! "$PYTHON_BIN" scripts/validate_env.py; then
  ENV_OK=false
  echo "WARN: Missing required env vars for ingest/supabase steps. Discovery and source enabling will continue."
fi

echo "INFO: Running discovery merge (online mode)."
"$PYTHON_BIN" -m discovery \
  --mode fast \
  --stop-after-candidates 50 \
  --max-domains "$MAX_DOMAINS" \
  --max-pages-per-domain "$MAX_PAGES_PER_DOMAIN" \
  --out "$REGISTRY_PATH"

echo "INFO: Auto-enabling top discovered sources."
"$PYTHON_BIN" -m discovery.enable_top \
  --registry-path "$REGISTRY_PATH" \
  --min-score 0.90 \
  --limit 20 \
  --write

if [[ "$ENV_OK" != "true" ]]; then
  echo "WARN: Skipping ingest/smoke/supabase checks because required env vars are not configured."
  exit 0
fi

echo "INFO: Running ingestion batch with claim-limit=10."
bash scripts/run_ingest.sh --claim-limit 10

echo "INFO: Running smoke check."
"$PYTHON_BIN" scripts/smoke_check_e2e.py

echo "INFO: Running Supabase rows + duplicate check."
"$PYTHON_BIN" scripts/check_supabase_rows.py
