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

PROFILE="hourly_fast"
CLAIM_LIMIT=""
CLAIM_LIMIT_OVERRIDE=false
RESET_QUEUE=false
PROOF_MODE=false
DRY_RUN=false
EXTRACT_NOW=false
COLLECTOR_ONLY=""
COLLECTOR_ONLY_OVERRIDE=false
RUNNER_EXTRA_ARGS=()

default_claim_limit_for_profile() {
  local profile="$1"
  case "$profile" in
    hourly_fast) echo "150" ;;
    daily_full) echo "1000" ;;
    admin_manual) echo "200" ;;
    *) echo "150" ;;
  esac
}

usage() {
  cat <<'EOF'
Usage: bash scripts/run_ingest.sh [options] [runner_args...]

Options:
  --profile NAME    Ingestion profile: hourly_fast|daily_full|admin_manual (default: hourly_fast)
  --claim-limit N   Max claimed queue items for processing stage (profile default unless provided)
  --dry-run         Do profile selection only (no queue/DB mutation)
  --extract-now     Enable inline extraction in runner (only valid with --profile admin_manual)
  --collector-only  Force collector-only mode (no AI/OCR extraction path)
  --no-collector-only
                    Disable collector-only mode explicitly
  --reset-queue     Set QUEUE_RESET_ON_START=true for the first ingest run
  --proof           Run full E2E proof: validate_env -> migrations -> ingest -> smoke -> process-only ingest -> smoke -> duplicate check
  -h, --help        Show this help text
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --claim-limit)
      if [[ $# -lt 2 ]]; then
        echo "ERROR: --claim-limit requires a numeric value." >&2
        exit 2
      fi
      CLAIM_LIMIT="$2"
      CLAIM_LIMIT_OVERRIDE=true
      shift 2
      ;;
    --profile)
      if [[ $# -lt 2 ]]; then
        echo "ERROR: --profile requires a value." >&2
        exit 2
      fi
      PROFILE="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --extract-now)
      EXTRACT_NOW=true
      shift
      ;;
    --collector-only)
      COLLECTOR_ONLY="true"
      COLLECTOR_ONLY_OVERRIDE=true
      shift
      ;;
    --no-collector-only)
      COLLECTOR_ONLY="false"
      COLLECTOR_ONLY_OVERRIDE=true
      shift
      ;;
    --reset-queue)
      RESET_QUEUE=true
      shift
      ;;
    --proof)
      PROOF_MODE=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      RUNNER_EXTRA_ARGS+=("$1")
      shift
      ;;
  esac
done

PROFILE="$(printf "%s" "$PROFILE" | tr '[:upper:]' '[:lower:]')"
if [[ "$PROFILE" != "hourly_fast" && "$PROFILE" != "daily_full" && "$PROFILE" != "admin_manual" ]]; then
  echo "ERROR: --profile must be one of hourly_fast, daily_full, admin_manual." >&2
  exit 2
fi

if [[ "$CLAIM_LIMIT_OVERRIDE" != "true" ]]; then
  CLAIM_LIMIT="$(default_claim_limit_for_profile "$PROFILE")"
fi

if ! [[ "$CLAIM_LIMIT" =~ ^[0-9]+$ ]] || [[ "$CLAIM_LIMIT" -le 0 ]]; then
  echo "ERROR: --claim-limit must be a positive integer." >&2
  exit 2
fi

if [[ "$PROOF_MODE" == "true" && "$DRY_RUN" == "true" ]]; then
  echo "ERROR: --proof cannot be combined with --dry-run." >&2
  exit 2
fi

if [[ "$EXTRACT_NOW" == "true" && "$PROFILE" != "admin_manual" ]]; then
  echo "WARN: --extract-now is only applied for profile=admin_manual. Ignoring for profile=${PROFILE}."
  EXTRACT_NOW=false
fi

if [[ "$COLLECTOR_ONLY_OVERRIDE" != "true" ]]; then
  case "$PROFILE" in
    hourly_fast|daily_full) COLLECTOR_ONLY="true" ;;
    admin_manual) COLLECTOR_ONLY="false" ;;
    *) COLLECTOR_ONLY="true" ;;
  esac
fi

if [[ "$COLLECTOR_ONLY" == "true" && "$EXTRACT_NOW" == "true" ]]; then
  echo "WARN: --extract-now is ignored in collector-only mode."
  EXTRACT_NOW=false
fi

extract_runner_counts() {
  local log_file="$1"
  "$PYTHON_BIN" - "$log_file" <<'PY'
import re
import sys

path = sys.argv[1]
inserted = 0
updated = 0
unknown = 0
pattern = re.compile(r"db_inserted=(\d+)\s+\|\s+db_updated=(\d+)\s+\|\s+db_unknown=(\d+)")

try:
    lines = open(path, encoding="utf-8", errors="ignore").read().splitlines()
except OSError:
    print("0 0 0")
    raise SystemExit(0)

for line in lines:
    match = pattern.search(line)
    if match:
        inserted = int(match.group(1))
        updated = int(match.group(2))
        unknown = int(match.group(3))

print(f"{inserted} {updated} {unknown}")
PY
}

extract_smoke_metric() {
  local metric_name="$1"
  local log_file="$2"
  local value
  value="$(grep -Eo "${metric_name}=[0-9]+" "$log_file" | tail -n 1 | cut -d= -f2 || true)"
  if [[ -z "$value" ]]; then
    echo "0"
    return
  fi
  echo "$value"
}

queue_counts_json() {
  "$PYTHON_BIN" - <<'PY'
import json

from runner.persistent_queue import get_queue_status_counts

print(json.dumps(get_queue_status_counts(), sort_keys=True))
PY
}

run_ingest_once() {
  local label="$1"
  local reset_flag="$2"
  local log_file="$3"
  local mode="$4"
  local -a cmd
  cmd=("$PYTHON_BIN" runner/run_all.py --profile "$PROFILE" --claim-limit "$CLAIM_LIMIT")
  if [[ "$EXTRACT_NOW" == "true" ]]; then
    cmd+=(--extract-now)
  fi
  if [[ "$COLLECTOR_ONLY" == "true" ]]; then
    cmd+=(--collector-only)
  fi
  if [[ "$mode" == "process-only" ]]; then
    cmd+=(--process-only)
  fi
  if [[ "$DRY_RUN" == "true" ]]; then
    cmd+=(--dry-run)
  fi
  if [[ ${#RUNNER_EXTRA_ARGS[@]} -gt 0 ]]; then
    cmd+=("${RUNNER_EXTRA_ARGS[@]}")
  fi
  echo "INFO: Starting ingestion run [$label] (profile=${PROFILE}, claim_limit=${CLAIM_LIMIT}, collector_only=${COLLECTOR_ONLY}, reset_queue=${reset_flag}, mode=${mode}, dry_run=${DRY_RUN})"
  QUEUE_RESET_ON_START="$reset_flag" "${cmd[@]}" 2>&1 | tee "$log_file"
}

run_smoke_once() {
  local label="$1"
  local log_file="$2"
  echo "INFO: Running smoke check [$label]"
  "$PYTHON_BIN" scripts/smoke_check_e2e.py 2>&1 | tee "$log_file"
}

if [[ "$PROOF_MODE" == "true" ]]; then
  echo "INFO: Proof mode enabled."
  "$PYTHON_BIN" scripts/validate_env.py

  echo "INFO: Applying database migrations."
  "$PYTHON_BIN" database/migrations.py

  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT

  RUN1_LOG="$TMP_DIR/ingest_run1.log"
  RUN2_LOG="$TMP_DIR/ingest_run2.log"
  SMOKE1_LOG="$TMP_DIR/smoke_run1.log"
  SMOKE2_LOG="$TMP_DIR/smoke_run2.log"
  CHECK_LOG="$TMP_DIR/check_rows.log"

  # Proof mode is deterministic: always reset queue before run-1.
  run_ingest_once "proof-1" "true" "$RUN1_LOG" "normal"
  run_smoke_once "proof-1" "$SMOKE1_LOG"

  run_ingest_once "proof-2" "false" "$RUN2_LOG" "process-only"
  run_smoke_once "proof-2" "$SMOKE2_LOG"

  set +e
  "$PYTHON_BIN" scripts/check_supabase_rows.py 2>&1 | tee "$CHECK_LOG"
  CHECK_EXIT=${PIPESTATUS[0]}
  set -e

  read -r RUN1_INSERTED RUN1_UPDATED RUN1_UNKNOWN <<<"$(extract_runner_counts "$RUN1_LOG")"
  read -r RUN2_INSERTED RUN2_UPDATED RUN2_UNKNOWN <<<"$(extract_runner_counts "$RUN2_LOG")"

  HEALTH_STATUS="$(extract_smoke_metric "health_code" "$SMOKE2_LOG")"
  SEARCH_TOTAL="$(extract_smoke_metric "search_total" "$SMOKE2_LOG")"
  FACETS_COUNT="$(extract_smoke_metric "facets_count" "$SMOKE2_LOG")"
  QUEUE_COUNTS="$(queue_counts_json)"
  DUPLICATES_COUNT="$(extract_smoke_metric "duplicates" "$CHECK_LOG")"
  DISTINCT_SOURCE_LINKS="$(extract_smoke_metric "distinct_source_links" "$CHECK_LOG")"
  TOTAL_ROWS="$(extract_smoke_metric "total" "$CHECK_LOG")"

  DEDUPE_HELD="false"
  if [[ "$DUPLICATES_COUNT" -eq 0 ]]; then
    DEDUPE_HELD="true"
  fi

  echo "PROOF_SUMMARY:"
  echo "- run1_db_inserted=${RUN1_INSERTED}"
  echo "- run1_db_updated=${RUN1_UPDATED}"
  echo "- run1_db_unknown=${RUN1_UNKNOWN}"
  echo "- run2_db_inserted=${RUN2_INSERTED}"
  echo "- run2_db_updated=${RUN2_UPDATED}"
  echo "- run2_db_unknown=${RUN2_UNKNOWN}"
  echo "- queue_counts=${QUEUE_COUNTS}"
  echo "- api_health_status=${HEALTH_STATUS}"
  echo "- api_jobs_search_total=${SEARCH_TOTAL}"
  echo "- api_facets_source_types_count=${FACETS_COUNT}"
  echo "- total_rows=${TOTAL_ROWS}"
  echo "- distinct_source_links=${DISTINCT_SOURCE_LINKS}"
  echo "- duplicates=${DUPLICATES_COUNT}"
  echo "- dedupe_held=${DEDUPE_HELD}"

  if [[ "$CHECK_EXIT" -ne 0 ]]; then
    exit "$CHECK_EXIT"
  fi

  exit 0
fi

if [[ "$DRY_RUN" == "true" ]]; then
  echo "INFO: Dry-run enabled; skipping database migrations."
elif [[ -n "${SUPABASE_DB_URL:-}" ]]; then
  echo "INFO: SUPABASE_DB_URL detected; applying database migrations."
  "$PYTHON_BIN" database/migrations.py
else
  echo "INFO: SUPABASE_DB_URL not set; skipping database migrations."
fi

RESET_FLAG="false"
if [[ "$RESET_QUEUE" == "true" ]]; then
  RESET_FLAG="true"
fi

echo "INFO: Starting ingestion runner."
RUNNER_CMD=("$PYTHON_BIN" runner/run_all.py --profile "$PROFILE" --claim-limit "$CLAIM_LIMIT")
if [[ "$EXTRACT_NOW" == "true" ]]; then
  RUNNER_CMD+=(--extract-now)
fi
if [[ "$COLLECTOR_ONLY" == "true" ]]; then
  RUNNER_CMD+=(--collector-only)
fi
if [[ "$DRY_RUN" == "true" ]]; then
  RUNNER_CMD+=(--dry-run)
fi
if [[ ${#RUNNER_EXTRA_ARGS[@]} -gt 0 ]]; then
  RUNNER_CMD+=("${RUNNER_EXTRA_ARGS[@]}")
fi
QUEUE_RESET_ON_START="$RESET_FLAG" "${RUNNER_CMD[@]}"
