# Run tracking, fit budgets and UI fixes — what changed and how to deploy it

Branch: `claude/run-tracking-fit-budgets` (on top of `main` at `f0fb5c9`, "Forecast hourly data (#122)").
Status: pushed to GitHub, **not merged to `main`**, no pull request opened yet.

This note covers the work on this branch, the work another session has in
progress on a second branch, and the steps to deploy.

## Why this work was done

An audit of the app found three things:

1. A forecast could look stuck for minutes. On a year of hourly data one model
   fit ran 227 seconds against a 60-second budget, because the budget was only
   checked between backtest folds.
2. Running several forecasts at once was hard to follow. Queued runs showed a
   bare "22%", only one run could be watched, and a batch sent to the
   background disappeared from the screen.
3. Several limits were silent: 24 drivers could be ticked but only 4 are used,
   charts cut their data without saying so, and one option in the form sent
   values the API rejects.

## What is on this branch

### Runs and the engine

- **Windows worker cleanup.** A timed-out or cancelled forecast worker is now
  really stopped on Windows (`taskkill` on the process tree). Before, the code
  raised on the missing `signal.SIGKILL` and the worker kept running.
  `backend/app/services/job_runner.py`.
- **Fits stop at their time budget.** A new per-fit deadline
  (`backend/app/forecasting/deadline.py`) is honoured inside Holt-Winters, ETS,
  SARIMAX and the tuning search, not only between folds. Measured on a year of
  hourly data: ETS 227 s → 60 s, SARIMAX 211 s → 60 s, whole run 242 s → 197 s,
  and gradient boosting now gets a turn instead of "Not tried".
- **Behaviour change in model selection.** A model stopped by its budget now
  still competes if it finished at least half its folds. Before, it was always
  discarded. The run's diagnostics report `fit_budget.enforcement` as
  `cooperative` instead of `advisory`.
- **Queue position for batches.** Each measure in a forecast batch reports
  `queue_ahead` from the API.

### Run tracking and the forecast form

- **Activity tray.** Every active run and batch is tracked and listed with its
  stage, queue position, elapsed time from the run's own start, percent, and
  Cancel / Retry / Stop watching. It replaces the single progress pill.
  `frontend/components/dashboard/forecast-activity.tsx`, `frontend/stores/ui-store.ts`.
- **Stalled and lost runs are named.** "No update for a minute" after 60 s of
  silence, and "Lost track of this run" when progress cannot be read.
- **One live connection.** Only one run holds a live stream; the others are
  polled, so several tracked runs cannot exhaust the browser's connections.
- **A second forecast can be started** while one is running, and a batch sent
  to the background can be reopened with its "Retry failed" action.
- **Form.** Errors appear beside the Run button and on the field; closing an
  edited form asks first.
- **Queued runs look queued.** "Queued · 2 ahead" with a striped bar, instead
  of a bare percentage. The queued bar was invisible before because the class
  merge stripped its colour.
- **Metric focus works.** The form sent an `smape` weight that the API
  rejects; it now sends MASE.

### Limits and polish

- **Horizon limits per frequency.** Hourly forecasts can go to 720 periods
  (was 365); other frequencies stay at 365. `GET /api/health/capabilities`
  now also returns `max_drivers_used`, `per_series_models` and `horizon_limits`.
- **Header menus** mark the selected run and scenario with a check.
- **Dates keep their year** when a range spans years or is not this year.
- **Charts say what was cut**: "Last N of M periods", "Top 8 of N".
- **Model names** read "SARIMAX" and "Auto-ETS", not "Sarimax" and "Ets".
- **Tables** sort text columns A–Z on the first click.
- **Form controls** have a border that meets 3:1 contrast in both themes.
- **Chart palette** has eight colour-blind-safe colours and no longer reuses
  the status red and green.

### Not finished (still to do)

- Making long hourly series cheap enough that ETS, SARIMAX and gradient
  boosting are scored on all folds. They now stop on time but still complete
  only one fold of five on a year of hourly data, so they are still discarded.
- Giving up on a model that is far past its budget (a backstop).
- The Docker/Celery worker setting: `docker-compose.yml` runs the worker with
  `FORECAST_CANDIDATE_WORKERS=2`, which starts a process pool inside a Celery
  worker and fails. Production does not use Celery, so it is not affected.
- Prophet daily and weekly seasonality for hourly data, and tying the tuning
  horizon to the run's horizon.
- The number field for the form is written
  (`frontend/components/dashboard/number-field.tsx`) but not connected.
- Notes in the form about the driver limit and the per-series model list.

### How it was checked

- Frontend: `npx tsc --noEmit` clean; `npx vitest run` 351 tests passed.
- Backend: 317 tests passed across the 17 test files covering the changed
  code. The whole backend suite has not been run on the combined result.
- The new screens have not been looked at in a browser, and the browser
  (Playwright) tests have not been run.
- Not every changed line has been reviewed by hand.

## Work in another session (not on this branch)

A second session worked in a separate worktree on branch
`claude/audit-perf-fixes`. It is pushed to GitHub at `b738250` (five commits on
top of `main`), **not merged, no pull request**. The summary below is taken from
its commit messages; the code has not been reviewed from this branch.

- **The progress stream no longer holds a database connection** while it is
  open (`dc74c0c`).
- **Fewer database round trips.** A request that never reads opens no
  transaction, and the caller's account is read once per request (`88c505d`).
- **Dataset mapping and coverage are faster**, and coverage is fixed for tables
  with covariates (`e72e699`).
- **The landing page is lighter.** The signed-in app's code, font and
  prefetches stay off it; the app pages move under an `(app)` route group
  (`46a2ce2`).

The two branches change no file in common, and a trial merge of one into the
other is clean, so they can be merged to `main` in either order. One thing to
know: that branch moves the page files to `frontend/app/(app)/<route>/page.tsx`.

Neither branch needs a database migration. That branch's own deployment needs,
if any, are not covered here.

## Deploying

Production deploys from `main` only: `deploy/aws/update-backend.sh` fetches
`main`, and `deploy/aws/release-commit.sh` refuses a commit that is not in the
release branch's history. So nothing on this branch reaches production until it
is merged.

This branch needs **no database migration, no new environment variable and no
dependency change**.

### 1. Before merging

```bash
# frontend
cd frontend && npm ci && npx tsc --noEmit && npx vitest run

# backend (uses a temporary SQLite database)
cd backend && pip install -r requirements.lock
PYTHONUTF8=1 python -m pytest -q
```

Then start the app locally, launch two or three forecasts at once, and check
the activity tray, the queued labels and cancel.

### 2. Merge

Open a pull request from `claude/run-tracking-fit-budgets` into `main` and
merge it once the checks pass.

### 3. Backend (AWS instance)

On the instance, over Session Manager:

```bash
sudo /opt/forecast/deploy/aws/update-backend.sh
```

Or without a shell:

```bash
aws ssm send-command \
  --instance-ids "$INSTANCE_ID" \
  --document-name AWS-RunShellScript \
  --parameters 'commands=["sudo FORCE=1 /opt/forecast/deploy/aws/update-backend.sh"]' \
  --query 'Command.CommandId' --output text
```

The script rebuilds, waits for health and checks that no model is missing. It
asks before interrupting forecasts that are running; `FORCE=1` skips the ask.

### 4. Frontend

The frontend is on Vercel, which builds `main` on merge. If you publish to S3
and CloudFront instead:

```bash
S3_BUCKET=<bucket> CLOUDFRONT_DISTRIBUTION_ID=<id> ./deploy/aws/deploy-frontend.sh
```

Deploy the backend first. The new frontend also works against the old backend
(it falls back when the new fields are absent), but queue positions in the
batch view and the hourly 720 limit need the new backend.

### 5. After deploying

- `GET /api/health` reports `"status":"ok"` and an empty `unavailable_models`.
- `GET /api/health/capabilities` includes `horizon_limits`.
- Start a forecast, then a second one while it runs: both appear in the tray,
  and the waiting one says "Queued".
- Pick a metric focus other than Balanced and run: it starts instead of
  failing.

### Rolling back

Revert the merge commit on `main`, then rerun steps 3 and 4. There is no
schema change to undo.

Full hosting details are in `deploy/aws/README.md` and `deploy/aws/runbook.md`.
