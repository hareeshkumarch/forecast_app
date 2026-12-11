# How a forecast is produced

Nothing about the fit is fixed in advance. Each series is profiled first
(`backend/app/forecasting/diagnostics.py`) to measure its seasonal period,
trend strength, intermittency, outliers and whether it needs a variance
transform. Every model then configures itself from that profile — the seasonal
period is detected rather than assumed, SARIMAX and ETS search their own
specifications by AICc, and gradient boosting scales its hyperparameters to the
training size.

Candidates are backtested over expanding (or rolling, on long histories)
windows, scored on a weighted blend of wMAPE/sMAPE/RMSE — or absolute error for
intermittent demand, where percentage metrics reward forecasting zero — and the
winner refits on the full history.

**Nothing leaks backwards from the future.** Every step that looks at the
values around a point is done inside the fold that is about to be scored, not
once over the whole history: the series profile, the variance transform, the
interpolation that fills a missing period, the clip that damps an outlier, and
the search for which column leads the target and by how many periods. Any one
of them done up front puts the validation window into its own training data,
and the only symptom is a reported accuracy better than the real one. A period
that was never observed is not scored at all — filling a gap invents a number,
and grading the model against it reports an accuracy nobody measured.

Models that tune their own hyperparameters search against the metrics the run
is scored by, and are evaluated the way they will really be used. Reading a
validation block out of a design matrix hands a recursive model the true last
observation at every step, so it is graded on one-step-ahead accuracy with the
answers in front of it — and the search then picks the settings that lean
hardest on the value it will not have.

## Optional models

Prophet is the one model kept out of `requirements.txt`, so that a plain
checkout stays light. **Docker images install it** — the `INSTALL_OPTIONAL_MODELS`
build arg defaults to `true` — so every deployment has the full ten-model
roster. Add it to a local virtualenv with:

```bash
pip install -r backend/requirements-optional.txt
```

Build a lean image without it, and the engine detects the gap and reports it
rather than failing: the model picker greys Prophet out, the run proceeds on
the other nine, and the comparison table records why the tenth is absent.

```bash
docker build --build-arg INSTALL_OPTIONAL_MODELS=false ./backend
```

To ask a running deployment what it can fit — this is the quickest way to
answer "is Prophet live on that box?" without a shell on it:

```bash
curl -s http://<host>/api/health | jq .unavailable_models        # [] when complete
curl -s http://<host>/api/health/capabilities | jq .             # per-model detail
```

Two notes on the pins, both of which have bitten this repo:

- **Prophet does not compile anything.** Since 1.1 the manylinux wheels ship
  `prophet/stan_model/prophet_model.bin` prebuilt, for x86-64 and aarch64
  alike. There is no Stan build at install time and none on first use.
- **`cmdstanpy` is pinned below 1.3.0 on purpose.** Prophet's wheel bundles a
  CmdStan tree with no makefile in it, because nothing there ever builds a
  model; cmdstanpy 1.3.0 made its path validation insist on one and so rejects
  the tree Prophet ships. Prophet itself only asks for `cmdstanpy>=1.0.4`, so
  an unpinned install resolves to a combination that *imports cleanly and
  fails every fit*. `requirements-optional.txt` pins 1.2.5, and the image runs
  a real fit at build time so the pair is checked before anything ships.

## Tuning what it decides

The numbers behind those decisions — metric weights, the interval weight, the
divergence ceiling, ensemble limits, search budgets, insight thresholds and the
drift limits — are settings rather than constants, and every one is documented
with its default in `.env.example`. They are range-checked at boot: a value
outside its range fails the start naming the variable, instead of quietly
producing a forecast nobody can account for. The scoring rule the API reports
is built from the weights actually in force, so a re-weighted deployment
describes itself correctly.

## Breakdowns

A grouped run is one question asked at several levels, so everything under the
headline number is answered by the same settings. A period a series has no row
for is a gap rather than a zero — a SKU nobody reported and a SKU that sold
nothing are different facts, and which one it is comes from the run's gap-fill
setting rather than from a hard-coded zero. The reducer is the run's own, so a
breakdown of an averaged measure is averaged. A driver, though, adds up the way
*its* name says it does: summing a price or a conversion rate over the rows in
a month gives a figure that grows with the row count.

A total that is negative or zero still gets a breakdown. Margin, net-of-returns
and balance measures go below zero routinely, and dividing by the signed total
used to discard every series under it and say nothing.

## Plans and stockouts

A column in the uploaded file can only lead the target, because next month's
value is not in the file yet. A price, a promotion or an event calendar is
different: it is decided before the month starts, so a forecast may read it,
but only as it stood when that forecast was issued. Plans are published to a
dataset on their own, one value per date and, optionally, per series, each
with its source and the moment it was published:

```bash
curl -s -X POST http://localhost:8000/api/datasets/<id>/drivers \
  -H 'Content-Type: application/json' \
  -d '{"kind": "known_future", "values": [
        {"name": "price", "target_date": "2027-01-01", "value": 9.5,
         "source": "pricing plan v3", "published_at": "2026-11-20T09:00:00Z"}]}'
```

Nothing is overwritten. A correction is a new value with a later
`published_at`. A different value for a version that already exists is refused
with a 409, and so is a publication time that has not happened yet. Each
backtest window then reads the plan as it had been published when that window
closed, and the final forecast reads it as of the moment the run was created.
A price cut decided in March therefore cannot make a January backtest look
prescient. A plan holds its value until the next date it names. A run asks for
plans by name (`known_future_drivers`), and SARIMAX and gradient boosting read
them alongside the target. A plan with no value for the first period of
history is not offered to them, and the accuracy report says so. A run reads
the plan published for the whole dataset (no `series`). Per-series plans are
stored and listed (`GET /api/datasets/{id}/drivers`), but the per-series models
do not read drivers.

Availability is published the same way with `"kind": "availability"`. It is
the share of the period the item could be bought: 1 if it was always in stock,
0 if it was out of stock throughout. A run that names one
(`availability_driver`) treats a period below 0.9 as out of stock. What sold
then is a floor on demand, not demand. Inside each training window it is
raised to what the in-stock periods around it suggest, and no backtest is
scored on it. History and totals still show what was recorded. In a grouped
run each series reads its own availability, keyed by the columns it is grouped
on (`"series": {"region": "Europe"}`), and records how many periods it treated
that way.

Neither effect is assumed. The run's diagnostics, and the `inputs` section of
its accuracy report, give the winner's backtest score twice for each: with the
plan and without it, and with stockouts imputed and on the sales as recorded.

## What it refuses

A run that reports "completed" has to have done what it was asked, so the
things that cannot be done are refused rather than quietly skipped. A column
is checked for what it *holds*, not just that it exists — a text column chosen
as the target casts to a column of nulls and fails somewhere far from the
choice that caused it. A driver that is not numeric, or not in the dataset, is
named back rather than filtered out of the list in silence. A model roster
that matches nothing fails the run instead of falling back to the full roster
and reporting the winner as though it had been asked for. A horizon longer
than half the history is refused, because no backtest fold can be built that
measures a forecast that far out. And a series the profiler marks severe — no
usable rows, too few periods — stops there, because a number produced from
that is indistinguishable from a real one.

A target that never moves is not in that list. A discontinued line is the same
value in every period and the flat forecast is the right answer for it; what
the report says instead is that its accuracy cannot be measured, because every
percentage error divides by a total that does not change.

## After the fact

A finished run can be graded against data that arrived later
(`POST /api/forecasts/{id}/score`). Alongside accuracy and interval coverage the
scorecard reports a tracking signal — cumulative error in mean absolute
deviations — and marks the run as drifting when it has missed the same way in
period after period, which is the kind of error that will not correct itself.

Every run is pinned to the dataset version it trained on: the SHA-256 of the
stored file together with a digest of the mapping and settings in force
(`GET /api/datasets/{id}/versions`). Changing the mapping adds a version rather
than rewriting one, and a run whose stored file no longer matches its version
fails instead of training on different numbers. Grading appends each reading to
a named actuals feed per measure (`GET /api/datasets/{id}/actuals-feeds`), so a
restated figure sits beside the one it replaced, and records whether the source
agreed with the history the run was built on. The scorecard, the CSV and the
PDF all name the version trained on, the feed and the version graded against.

An import from a connector can be kept in sync. Tick *Keep in sync* when
importing, choose how often, and name the column that marks new rows (an
`updated_at` or the date itself); each sync then fetches only rows past the
last value it saw — in the database's own `WHERE`, for SQL sources — and
appends them. Without such a column every sync reloads the whole source. A
sync publishes a new version only when the data changed and it passes the
same checks as an upload; a run keeps reading the version it was pinned to,
because every version keeps its own file. If the date column, the target, a
series key or a driver goes missing or changes kind, nothing is published and
the sync waits for review: fix the source and sync again, or publish the new
schema and remap. Failures retry with backoff (5, 10, 20 minutes, capped at
the interval), a backfill reloads everything after a point so corrections at
the source come through, and every attempt is recorded
(`GET /api/connector-syncs`, `GET /api/connector-syncs/{id}/attempts`).

Google Sheets was the first cloud source to be built. Planners keep targets,
price plans and hand-kept actuals there, and it signs in with a service-account
key alone: no extra driver, no browser sign-in, and a read-only scope. Paste the
key file, share the sheet with the service account's address (Viewer is
enough), and give the spreadsheet's ID or its whole URL. The connection test
signs in and names the spreadsheet and its worksheets. Discovery lists every
worksheet that has a header row, with column types read from its first fifty
rows. An import reads one worksheet: row 1 holds the column names, and only as
many rows as the row limit are requested from Google. Numbers stay numbers,
dates arrive as the sheet displays them and are parsed like an upload's, and
empty rows are dropped. The key is only ever sent to Google's own token
endpoint, whatever its `token_uri` says. Both Google hosts go through the same
address checks as every other connector. Each refusal says what to change: the
address to share the sheet with, a Sheets API to enable, a deleted key, or a
worksheet name that does not exist. BigQuery, Snowflake and Salesforce stay
listed as *Configuration only* until each import has been built and checked the
same way.

A forecast can be saved as a plan that repeats it. Choose a schedule under
*Repeat* when running a forecast, tick *When this dataset gets new data*, or
both: the first run starts straight away and also checks the settings, so a
plan whose run would be refused is never saved. A scheduled run waits while the
plan's previous run is still going, and a new-data run starts once per change
of the stored file, so a sync that publishes a new version is followed by one
forecast on it (`/api/forecast-plans`). Completed runs are scored on their own
as soon as the dataset they are graded against reaches periods not yet scored,
using the same scorer as the button. Failed runs, plans that could not start,
syncs that wait for review or keep failing, automated plans whose data has
fallen behind, and runs that drift past the limits over at least
`DRIFT_ALERT_PERIODS` scored periods each raise one alert per subject
(`GET /api/alerts`): repeats add to its count instead of a new alert, an
acknowledged alert comes back if the cause happens again, and it closes itself
once the cause clears. Set `ALERT_EMAILS` to mail new alerts through the
configured SMTP server. Plans and alerts are on the Monitoring tab under
Scenarios.

`POST /api/forecasts/{id}/simulate` re-prices a finished run under a different
assumption. It re-prices — it does not refit, because the history under the new
assumption does not exist — and it says so, in a `method` field beside the
numbers. The bands widen with the size of the intervention, because a scenario
nothing measured is less certain than the forecast it came from. Volume and target shifts scale it directly; a driver multiplier
moves the total by that driver's own measured share of the movement, so asking
for 2× on a driver holding 40% of the impact lifts the forecast by 40%, not
100%. Drivers the run never found are refused rather than silently applied.

## About a minute

A forecast is meant to take about a minute, and that is an SLO rather than a
turn of phrase. Every stage of a run is timed
against its own budget — parse, validate, classify, features, fit, predict,
calibrate, persist — and the timings are persisted with the run in
`diagnostics.timings`. `tests/test_latency_budget.py` asserts the p95 of five
real runs over a reference dataset (104 weekly periods, one series, a nine-week
horizon) against the 60-second total.

The promise holds up to **500 series in one run**. Past that the run is queued
and reports progress instead of being served inline, and past 20,000 it is
refused with a message saying so — a count that high is almost always a grain
that accidentally includes an order or transaction reference. Both numbers live
in `app/core/budget.py` and are enforced by `admission()`, not left as a note.

Grouped runs and breakdowns read their per-period totals from DuckDB as
columns instead of row by row, and lay the series out as one matrix of series
by period. On one million rows over 156 weeks and 200 region-and-SKU groups
(Linux, four cores), fetching the 30,653 group-period rows fell from 33 ms to
3 ms and assembling the series from 44 ms to 8 ms, taking the whole grouped
query from 118 ms to about 56 ms median. DuckDB's own execution, about 40 ms,
is unchanged. `python -m benchmarks.grouped` times each stage separately.

The run dialog starts in **Fast** mode: five routed candidates over three
backtest folds. **Balanced** adds the heavier statistical and boosting models,
and **Thorough** uses the full roster over eight folds. Candidate backtests are
evaluated concurrently while their results are restored to the original model
order before scoring, so concurrency cannot change a tie or the reported rank.
Hyperparameters are searched rather than guessed, and the search is bounded by
the history available — see `app/forecasting/tuning.py`. Candidates are drawn
so that every value of every parameter is tried at least once: independent
random draws leave holes, and with eight candidates over a five-value
parameter it is better than even odds that some value is never tried at all,
which means the search cannot report that it was worse. They are then screened
on the earliest fold so only survivors pay for the rest, and the winner is
walked downhill one parameter at a time. That last step matters more than it
sounds: sampling leaves you at whichever scattered point happened to be lowest
rather than at the bottom of the dip it sits in. Over sixty random optima in a
512-point space, the search went from a mean of 1.87 steps away to 0.18, and
from 3 exact hits to 50, without landing worse in a single trial.

`TUNING_MAX_EVALUATIONS` caps the distinct settings a model tries across all
three steps, and every result is fitted once per validation window and then
reused. The walk downhill only spends what screening left under the cap, so on
long histories, where screening alone can use the default 24, raise the cap to
keep that last step. Each tuned model reports `tuning_evaluations` (settings
tried), `tuning_evaluation_cap` and `tuning_fits` (estimator fits). Requests,
`FORECAST_MAX_FOLDS` and the planner share one ceiling of 12 backtest folds;
a run records `requested_folds` beside the `folds` its history could hold.

`FORECAST_MODEL_CONCURRENCY` controls that per-run parallelism. Keep
`FORECAST_WORKERS × FORECAST_MODEL_CONCURRENCY` close to the machine's available
CPU cores; on a four-core host, `2 × 2` is the practical starting point.

Each worker warms up as the pool starts (`FORECAST_WARMUP`, on by default): it
loads the forecasting libraries and fits every model once on a small synthetic
series, so the first real run does not pay for that. On a Linux test box with
one worker, the first Fast run on 156 weekly points took 1.34 s from a cold
pool and 0.27 s after the warm-up, the same as later runs. The warm-up costs
about 2 s of background work and roughly 36 MB more memory per worker. A run
submitted while a worker is still warming up waits for it to finish. Each
worker's warm-up time is logged, and `/api/health/ready` reports how many
workers are warm. `python -m benchmarks.warmup` repeats the comparison.

## Why the fourth run has not started

Fitting is the one part of a run that needs a whole core, so `FORECAST_WORKERS`
of them happen at once and everything else waits. Start four runs on a
two-worker box and two of them are queued — which is not the same as slow, and
used to be indistinguishable from it: a run was marked `backtesting` before it
was submitted, so a queued run displayed 30% and "Backtesting candidate
models..." for as long as the runs ahead of it took.

Waiting is now a state. `app/services/job_runner.py` holds the admission gate,
a run that cannot start yet reports `waiting` with its position in the queue,
and the position is streamed as the queue moves — so the dialog says "2 ahead"
and then "next in line" rather than sitting on a bar that cannot move. `GET
/api/forecasts/monitoring` carries the whole queue under `queue`.

The gate is also what stops one run taking the machine. A grouped run submits
one piece of work per chunk of series, and a strict first-in-first-out queue
would let forty chunks lock every worker while a second run waited behind all
of them. A freed worker goes to the waiter whose run holds the fewest already,
with arrival order breaking ties: one run on its own still gets the whole pool,
and the moment a second wants in, the first stops being able to keep all of it.

The same shape appears inside a single run, and has the same answer. Candidates
are fitted `FORECAST_MODEL_CONCURRENCY` at a time, so with six candidates and
two lanes the last two have not started when the first two are half done; the
search now reports what is *fitting* alongside what is finished, rather than
going quiet between completions.

One genuine source of interference was underneath all of it. OpenBLAS sizes its
thread pool from the core count **per process**, so two pool workers each
fitting two candidates asked for eight runnable threads on a two-core instance.
Every fit then ran slower than it would have alone, and worst for whatever
started last. `FORECAST_BLAS_THREADS` (default 1) pins it in each worker, where
there is nothing left to win inside a fit and the parallelism worth having has
already been taken at the run and candidate level.

## Where an accuracy figure comes from

`GET /api/forecasts/{id}/accuracy` returns WAPE and signed bias by horizon and
by series class, the value the chosen model added over the best baseline that
ran beside it, and the provenance behind every figure: the commit, the model
and feature versions, and a hash of the settings that change what a forecast
decides. It says plainly whether the numbers are measured against outcomes that
have since arrived or against held-out stretches of the customer's own history,
because those are different claims.

`GET /api/forecasts/accuracy/headline` aggregates that into the single
percentage an accuracy section would print, weighted by periods scored rather
than averaged across runs. It returns `publishable: false` until at least three
runs over twenty-six periods stand behind it. The landing page does not show an
accuracy figure yet — publishing a live one is a decision about exposing one
deployment's numbers, and the endpoint is ready for whoever makes it.

## Benchmarking a release

`python -m benchmarks.historical` (inside `backend/`) measures the forecasting
pipeline on recorded history, so a change to selection, preparation or a model
can be judged before it ships. Each series is cut at rolling origins one
horizon apart, and its last horizon is held out once as an outer holdout that
no earlier cutoff or tuning step saw. At every cutoff it runs the incumbent —
the full model selection a run makes — each forced challenger (`--challengers`,
theta and ETS by default), and two baselines: the last value carried forward
and the last season repeated. Every method is scored on the same forecast
dates.

The report gives, for the rolling cutoffs and the outer holdout separately:
signed bias, error scaled by the series' own seasonal-naive error (so series of
any size can be pooled), wMAPE for smooth and erratic demand only, how many of
the planned forecast dates each method actually produced, the share of actuals
inside the 80% interval, and seconds per fit — overall, by step ahead and by
demand type, and by history: short (under two seasons before the holdout),
sparse (intermittent or lumpy demand) or dense. It ends with the incumbent's
skill against the better baseline and every other method's skill against the
incumbent.

With no arguments it runs on public-domain series shipped with statsmodels
(US quarterly macro aggregates, Mauna Loa CO2 and El Niño sea temperature by
month); none were used to tune the engine. That takes about twelve minutes on
one core, almost all of it the incumbent's model selection. `--corpus
orders.csv --time order_date --value revenue --series region --frequency
monthly` runs it on your own history instead. `--json` writes the report as
JSON, and `--against earlier.json` prints the change in outer-holdout error
since that report. It refuses the comparison when the protocol, the data (by
digest) or the settings differ, because those numbers do not compare.

`--pooled` adds a challenger that runs do not offer: one gradient-boosting
model trained across every series of a frequency at once. It sees each
series' identity, its recent values scaled to its own level, the calendar of
the period being forecast and how many periods ahead that is, so a series with
little history can borrow a season the others have shown. It is fitted once
per cutoff date on everything recorded by then. `--corpus panel` runs on a
synthetic panel of 28 related series: twelve dense, eight sparse and eight
launched in the last two to two and a half years. When the shared model was
added, it cut the outer-holdout scaled error against the incumbent by 41% on
the short-history series (0.70 against 1.18) and by 8% on the sparse ones, but
was 24% worse on the dense series and 10% worse overall on the rolling cutoffs,
for about 0.05 seconds of training per series. Runs keep fitting each series
on its own until the same comparison on real related history shows a gain
that holds.

---

## Remembering a mapping across a file that moved

The mapping somebody accepts is stored against a fingerprint of the schema —
every column name *and* dtype, hashed. That is the right fast path and was the
only one, which meant the case it exists for did not work. The same export
uploaded next month is routinely not byte-identical: one value gains a decimal
so polars reads Float64 where it read Int64, the source system appends a
column, a column that was always empty is dropped. Any of those and the
mapping was silently not found, and the person who carefully said which column
was the target was asked again with nothing explaining why.

`app/schema/recall.py` tries the fingerprint first and then the nearest stored
mapping: columns are compared by normalised name — `Net Revenue (USD)` and
`net_revenue_usd` are the same column — scored as Jaccard over the *union*, so
a file that lost six of ten columns does not score as a match. A mapping whose
date or target column is not in the new file is refused outright rather than
partly applied; the rest is carried under the new file's spelling, and columns
it named that are gone are reported rather than dropped in silence. Only an
exact fingerprint gets full confidence — a near match says so on the proposal,
because full confidence on a guess is what stops anybody checking it.

Column names are also matched through one typo. `reveneu`, `untis`, `amout`
and `saels` all scored zero, which is a target column the platform refuses to
notice over a transposition. The distance is Damerau rather than Levenshtein,
because a swap of two adjacent letters is the most common way a name is
mistyped and plain edit distance counts it as two. It is a tier below every
exact rule and it is guarded by a minimum length, since at four letters one
edit reaches `cost` from `coat`.
