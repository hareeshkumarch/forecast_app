# Forecasting Platform

A full-stack demand forecasting and analytics platform built with **FastAPI**, **Next.js (App Router)**, and **Supabase** (with a local **PostgreSQL** fallback).

---

## Architecture Overview

```
forecast-hub/
├── backend/          # FastAPI REST API, Alembic migrations, forecasting engine, Supabase/Postgres access
├── frontend/         # Next.js App Router UI, ECharts, Zustand state, Tailwind CSS
├── storage/          # Local persistent storage for uploads, exports, and SQLite/DuckDB
├── docker-compose.yml# Single-command local dev environment
└── .env.example      # Environment template
```

### Components

- **Backend (`/backend`)**:
  - FastAPI with async database access via SQLAlchemy & AsyncPG / Psycopg.
  - Alembic for database migrations.
  - In-process `ProcessPoolExecutor` for asynchronous ML model training and prediction.
  - A model roster that is fitted, backtested and ranked per run: naive,
    seasonal naive, Holt-Winters, auto-ETS, Theta, Croston/SBA, SARIMAX,
    gradient boosting, an ensemble, and Prophet when installed.
  - A serving layer built for one small box under real load: conditional reads,
    a version-keyed cache, a concurrency ceiling, circuit breaking and a
    Prometheus endpoint. See **How the API protects itself** below.

- **Frontend (`/frontend`)**:
  - Next.js 14+ with React Server Components & Client Components.
  - Modern dashboard with Interactive ECharts (`forecast-vs-actual`, category aggregations).
  - State management via Zustand & React Query.
  - Tailwind CSS + UI Primitives, light/dark theming and a density switch.
  - Responsive from phone to ultra-wide: the rails become drawers on narrow
    viewports and the panels size themselves with container queries.

- **Storage (`/storage`)**:
  - Local directory for dataset uploads, generated Parquet files, and exports.

---

## Where the data lives

Supabase is the store of record. Everything the platform persists — connectors,
datasets, forecast runs, per-series forecasts, insights and usage — is written
there. Point the API at it with either form:

```bash
# The connection string from Project Settings → Database → Connection string → URI
SUPABASE_DB_URL=postgresql://postgres:YOUR-PASSWORD@db.YOUR-PROJECT-REF.supabase.co:5432/postgres

# …or the project URL and the database password, and the host is derived
SUPABASE_URL=https://YOUR-PROJECT-REF.supabase.co
SUPABASE_DB_PASSWORD=your-password
```

The pooled host (`…pooler.supabase.com:6543`) is supported and detected: server-side
statement caching is turned off for it, because pgbouncer in transaction mode cannot
carry a prepared statement between statements.

**Local PostgreSQL is the fallback.** With no Supabase settings — a plain
`docker compose up`, or the test suite — the platform uses `DATABASE_URL`
unchanged. If Supabase *is* configured but cannot be reached when a process
starts, that process falls back to the local database, logs a warning, and
reports `status: degraded` from `/api/health`; Settings → *Where runs are stored*
shows the same thing in the UI. Set `DATABASE_FALLBACK_ENABLED=false` to refuse
the fallback and fail the boot instead.

The choice is made once per process, and Alembic migrates whichever store was
chosen — so migrations and the request path never disagree about where the
schema lives. API and Celery workers read the same settings, so they resolve to
the same database.

---

## Quick Start (Docker Compose)

Run the full stack (Database + Backend + Frontend) with one command:

```bash
docker compose up --build
```

- **Frontend UI**: [http://localhost:3000](http://localhost:3000)
- **Backend API**: [http://localhost:8000](http://localhost:8000)
- **Interactive API Docs (Swagger)**: [http://localhost:8000/docs](http://localhost:8000/docs)

Demo setup is off by default. Set `RUN_SEED_ON_STARTUP=true` only for a demo workspace.
Setup skips workspaces with real datasets. Older uploads keep their original source type,
even if their names match the sample.

### Refreshing a dataset

Each upload gets a separate dataset ID, even when the filename is reused. To keep a
version history on one dataset, configure a connector sync. The initial sync, full
reloads and backfills must fit within the row limit. A full reload replaces the
current snapshot and can remove rows that are missing from the source.

For incremental SQL imports, use a non-null cursor that increases as rows arrive.
SQL syncs fetch values strictly after the last cursor and keep equal values together
when paging. For late rows or corrections, backfill from a value **before** the
affected period. A file sync also picks up additions at the last cursor value
when that group still contains every previously imported row.

---

## Local Development (Without Docker)

### Backend Setup

1. Navigate to `backend/`:
   ```bash
   cd backend
   ```
2. Create and activate a Python virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```
3. Install dependencies (the hashed lock is what CI and the images use):
   ```bash
   pip install --require-hashes -r requirements.lock
   ```
4. Run migrations & start server:
   ```bash
   uvicorn app.main:app --reload --port 8000
   ```

### Frontend Setup

1. Navigate to `frontend/`:
   ```bash
   cd frontend
   ```
2. Install dependencies:
   ```bash
   npm install
   ```
3. Start dev server:
   ```bash
   npm run dev
   ```
4. Access the web interface at `http://localhost:3000`.

---

## Design notes

How the platform behaves, and why, in more depth than a setup guide needs:

- [Reading a customer's file](docs/data-intake.md): how uploads and connectors are
  profiled, mapped to columns and checked before anything is forecast.
- [How a forecast is produced](docs/forecasting.md): the model roster, selection,
  tuning, plans and stockouts, the one-minute budget, accuracy figures and the
  release benchmarks.
- [How the API protects itself](docs/api-protection.md): conditional reads, the
  cache, rate limits, load shedding, stream admission, circuit breaking,
  workspaces, timeouts, draining, retention, recovery and metrics.
- [Charts for a panel run](docs/panel-charts.md): which charts a run over many series
  gets, and the question each one answers.

---

## Keyboard

| Key | Action |
| --- | --- |
| `⌘K` / `Ctrl+K` | Command palette |
| `N` | New forecast |
| `U` | Upload dataset |
| `I` | All insights |
| `T` | Toggle theme |
| `[` | Collapse / expand the sidebar |

---

## Testing

- **Backend tests**: `pytest` inside `backend/`
- **Frontend unit tests**: `npm test` inside `frontend/`
- **Frontend layout tests**: `npm run test:e2e` inside `frontend/` — builds and
  serves the app, then asserts the responsive contract at four viewports. It is
  a production build rather than `next dev` because Fast Refresh recompiles a
  route on first navigation and the rebuild lands mid-click, dropping it. Point
  the tests at a server you are already running with `E2E_BASE_URL`.
