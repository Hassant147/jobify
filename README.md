# PakGov-Jobs-AI

PakGov-Jobs-AI crawls Pakistani government job sources, stores normalized jobs in Supabase, and serves:
- a FastAPI backend (`api/`) for search, facets, stats, and saved searches
- a Next.js frontend (`web/`) with filters, auth, and saved-search actions
- an alert foundation script (`alerts/run_alerts.py`) for new-match checks

## Project Structure

- `crawlers/`: source crawlers.
- `processor/`: AI/text processing utilities.
- `database/`: migrations and DB/Supabase client logic.
- `api/`: FastAPI endpoints.
- `alerts/`: saved-search alert runner script.
- `web/`: Next.js App Router frontend.
- `runner/`: crawler orchestration.
- `tests/`: backend tests.

## Required Environment Variables

### Backend (`.env` at repo root)

Copy `.env.example` to `.env`.

- `SUPABASE_URL` (required for API auth verification and SDK API calls)
- `SUPABASE_ANON_KEY` (required with `SUPABASE_URL`)
- `SUPABASE_DB_URL` (required for migrations)
- `GROQ_API_KEY` (optional; AI extraction mode)
- `GROQ_MODEL` (optional, default `groq/compound-mini`)
- `GROQ_RPM_LIMIT` (optional, default `30`)
- `GROQ_DAILY_REQUEST_LIMIT` (optional, default `250`)
- `GROQ_DAILY_BUDGET_SOFT_CAP` (optional, default `200`)
- `OCR_ENABLED` (optional, default `true`)
- `EMBEDDING_DIM` (optional, default `768`)
- Optional runtime tuning:
- `HTTP_TIMEOUT_SECONDS`
- `HTTP_MAX_RETRIES`
- `CRAWL_DELAY_SECONDS`
- `CRAWL_JITTER_RATIO`
- `USER_AGENT`
- `LOG_LEVEL`
- `COLLECTOR_MAX_DETAIL_FETCH_PER_RUN` (optional, default `5000`)

### Frontend (`web/.env.local`)

Copy `web/.env.example` to `web/.env.local`.

- `NEXT_PUBLIC_API_BASE_URL` (example: `http://localhost:8000`)
- `NEXT_PUBLIC_SUPABASE_URL` (same project URL as backend)
- `NEXT_PUBLIC_SUPABASE_ANON_KEY` (same anon key as backend)

## Run Backend API

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt

# Apply DB migrations
python database/migrations.py

# Run API
uvicorn api.main:app --reload --port 8000
```

API docs:
- `http://localhost:8000/docs`

## Run Frontend

```bash
cd web
npm install
cp .env.example .env.local
npm run dev
```

Frontend URL:
- `http://localhost:3000`

## Run Alert Foundation Script

```bash
. .venv/bin/activate
python alerts/run_alerts.py
```

The script prints per-saved-search matches since the last check and updates `search_alert_state.last_checked_at`.

## Run Tests (Backend)

```bash
. .venv/bin/activate
pytest -q
```
