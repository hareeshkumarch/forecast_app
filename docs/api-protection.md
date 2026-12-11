# How the API protects itself

Nine mechanisms, each answering a different question. They are described here
together because they are easy to confuse and their failure modes are not.

## Conditional reads — "has anything changed?"

Every dashboard read (`/api/dashboard/*`, `/api/insights`) offers a weak `ETag`
alongside `Cache-Control: private, no-cache`. A browser that already holds the
answer sends it back in `If-None-Match` and gets `304 Not Modified` — before
the aggregate queries run, not after. The saving is the query fan, not the
bytes.

The validator is a digest of everything the answer depends on: the run's
`updated_at`, its scored timestamps, its status, the high-water mark of its
insights, the query that selected it, `APP_VERSION`, and a token derived from
the response model's own JSON schema. Nothing has to be remembered or bumped
by hand — a renamed field changes the schema, which changes the validator,
which refetches. The one change no automatic signal can see is a response that
keeps its shape and carries a different number, and that is what `APP_VERSION`
is for: set it to the build id on deploy.

`no-cache` is not "do not store": it means "store it, and ask before using
it". That is the contract that makes staleness impossible while still costing
only a 304 on a repeat view. The frontend's fetch wrapper matches it: reads
go out with `cache: "no-cache"` (always ask, but keep the copy so the question
carries an `If-None-Match`), writes stay `no-store`.

## Read-through cache — "has this process worked it out already?"

`app/core/cache.py` holds assembled dashboard answers under keys that contain
the same version token. This is the design decision worth knowing: **an entry
cannot go stale, only unused.** Change anything the answer depends on and the
key changes, so the old entry is unreachable garbage that ages out on TTL and
LRU. There is no invalidation anybody can forget — `forget_run` exists to
reclaim memory promptly, not to keep answers correct.

Concurrent misses on one key are coalesced: ten tabs opening the same
dashboard wait on one computation rather than starting ten. On a two-vCPU box
the load a cache sheds is the correlated load, and correlated load is the load
that hurts.

## Rate limiting — "is this client asking for too much?"

Per-IP sliding windows, ahead of routing, with per-route rules. See
`app/core/ratelimit.py`.

## Load shedding — "is this box already doing as much as it usefully can?"

Past `MAX_CONCURRENT_REQUESTS` in flight, requests get `503` with `Retry-After`
immediately. A rate limit cannot answer this question: fifty honest clients
arriving while a forecast holds both vCPUs are not abusing anything, and the
requests they queue behind each other come back to browsers that gave up
minutes ago. Health checks and the SSE progress streams are exempt — the first
is how the load balancer decides this instance is alive, and the second is
open for the length of a run.

The ceiling sits *inside* the rate limiter on purpose. A flood from one client
should be refused as that client's flood, not absorbed as anonymous load that
then sheds everybody else.

## Stream admission — "how many live connections may one client hold?"

The exemption above is what makes this necessary. A stream is held for as long
as a browser tab is, so counting it as a request would let four dashboards
spend an allowance sized for a thousand — and with the two limiters standing
aside, nothing bounded how many a client could open. `app/core/streams.py`
does: a lease per connection, counted per account where there is one so that an
office behind a single NAT is not treated as one client, and per process.

The lease is taken before the endpoint reads anything, so a client already at
its ceiling costs a dictionary lookup rather than a database round trip. Past
it, a `429` with `Retry-After` — which the page survives, because both streams
fall back to polling. Connections also carry a lifetime and end themselves, so
a tab forgotten on Friday is not still holding a socket on Monday, and a
`retry:` hint goes out on connect so a restart is not every tab returning in
the same three seconds.

## Circuit breaking — "is this dependency worth calling right now?"

`app/core/breaker.py` sits in front of the model provider that rewrites insight
wording, where eight calls fan out at once. After a few *transport* failures —
timeouts, refused connections, 429, 5xx — calls stop for a cooldown, then one
trial decides for everybody.

What does **not** count is the interesting half: a 401, a 403 or a 404 is an
answer, it arrives promptly, and it is fixed by somebody changing a setting.
Tripping on those would make the person who has just pasted a corrected key
wait out a cooldown to find out it works. Pressing *check the key* on the
insights screen goes straight past the breaker for the same reason — and a
successful probe closes the circuit for the rewrite path too.

An open breaker is reported in `/api/health` under `dependencies` and is
deliberately **not** folded into `status`. The load balancer reads `status`,
and taking an instance out of service because an optional nicety is
unreachable turns somebody else's outage into ours.

## Who a request is from

Every one of the limits above is keyed to a client, so the whole set is only
as sound as the answer to that question. `X-Forwarded-For` is a list each
proxy appends to, and CloudFront — which is what sits in front of this API —
appends the viewer's address to whatever the viewer sent. A request carrying
`X-Forwarded-For: <anything>` therefore arrives as `<anything>, <the real
address>`, and reading the *left* of that reads a value the caller chose: one
header, and a fresh rate-limit window on every request.

So the entry is counted from the right. `RATE_LIMIT_TRUSTED_PROXY_HOPS` says
how many proxies of ours are in front — one for CloudFront alone, two behind a
load balancer as well. `RATE_LIMIT_TRUSTED_PROXIES` closes the rest of it for
the day the origin stops being reachable directly: name the addresses the
header is believed from, and a request from anywhere else is counted against
its socket, which is the one thing a caller cannot choose.

## Workspaces — "whose data is this?"

One deployment can hold several customers. Connectors, syncs, datasets, runs,
batches, plans, schema mappings, exports, alerts, LLM usage and the change audit
each belong to a workspace, and a request reads and writes inside exactly one.
The filter is applied to every query the ORM sends, `session.get`, counts,
joins and bulk updates included, so a route cannot forget it. A row that names
another workspace, or one moved out of the workspace it was read in, is refused
with `403 outside_workspace` before it reaches the database.

A request picks its workspace with `X-Workspace-Id: <id>`. A stream
(`GET …/events`) cannot set headers from a browser, so it may carry
`?workspace_id=<id>` instead; anywhere else that parameter is ignored. With
neither, the request lands in the `Default` workspace when the caller can reach
it, otherwise in the first workspace they were given. Existing data migrates
into `Default`, so a deployment with one customer never has to know any of this.
Connector names, idempotency keys and remembered mappings are unique per
workspace: two customers may both call a connector `shopify`, and one cannot
replay the other's request by guessing its key.

Who reaches what:

- An administrator reaches every workspace with every permission.
- Everyone else keeps their own role in `Default`, and is given other
  workspaces with `PUT /api/workspaces/{id}/members` as `member` or `viewer`.
  Inside such a workspace their permissions are capped at a member's, so a
  membership never makes anyone an administrator. `confined: true` keeps a
  person out of every workspace they are not a member of, `Default` included —
  the setting for a customer's own staff.
- `GET /api/workspaces` lists what the caller can reach, with the permissions
  they hold in each; the dashboard shows a switcher when there is more than one.

A script or integration gets a service account, not a person's sign-in:

```bash
curl -X POST "$API/api/workspaces/$WORKSPACE/service-accounts" \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"name": "nightly-import", "permissions": ["read", "dataset:write"], "expires_in_days": 90}'
```

The response carries the token (`fsa_…`) once; only its SHA-256 is kept, and
`token_prefix` is what identifies it afterwards. Sent as
`Authorization: Bearer fsa_…`, it acts in its own workspace and nowhere else —
the header cannot move it — with only the permissions it was issued. Nothing
listed means read only, and a permission beyond a member's (managing users,
issuing more accounts) is refused at issue time. `DELETE
…/service-accounts/{account_id}` revokes it; a revoked or expired token is a
`401`. Its writes are audited under `service:<account id>` in its workspace,
and `last_used_at` says whether anything still uses it.

Work that runs later runs where it was asked for: a queued forecast and each of
its series carry the workspace they were submitted in, and the scheduler,
automation and retention passes go through every workspace in turn, so one
workspace's failure is logged and does not stop the rest. Health, metrics and
storage checks stay deployment-wide, and a workspace cannot yet be deleted
through the API.

## Statement timeouts — "how long may one query hold a connection?"

Every mechanism above refuses work that has not started. None of them can
touch work already running, and a query with nothing to stop it holds one of
ten pooled connections for as long as it takes — so a handful of them leaves
the box up, healthy, and answering nothing.

`SET LOCAL statement_timeout` per transaction, which is the only form that
survives pgbouncer in transaction mode. Reads take
`DB_STATEMENT_TIMEOUT_SECONDS` (30s); the sessions that persist a run take
`DB_WRITE_TIMEOUT_SECONDS` (300s), because a grouped forecast writes one row
per period per series per kind and that is slow rather than stuck. asyncpg's
own `command_timeout` sits under both as a backstop for anything running
outside a transaction.

## Draining — "may this instance be taken away yet?"

`/api/health` answers whether the process is alive, which stays true right up
to the moment it exits. `/api/health/ready` answers whether it should be sent
traffic, and goes false the instant a shutdown begins. Answering both with one
endpoint meant a redeploy looked healthy while it was already tearing down.

On SIGTERM the scheduler stops admitting new model work and the process waits
`SHUTDOWN_DRAIN_SECONDS` for the runs already going. Most runs are about a
minute, so most of them land instead of coming back as "the service restarted
before this run finished". Live streams are closed first, because uvicorn waits
for every open connection before it runs lifespan shutdown at all — an open
dashboard used to defer the drain past the SIGKILL, so it never ran.

The wait only works because four numbers agree: uvicorn's
`--timeout-graceful-shutdown` (10s, in `entrypoint.sh`) bounds closing those
connections, the drain (45s) runs after it, and both fit inside the container's
`stop_grace_period` (75s), which fits inside the unit's `TimeoutStopSec` (120s).
Raise one and raise all four, or docker sends SIGKILL part-way through and the
wait buys nothing.

## Retention — "what may this deployment forget?"

Nothing, until somebody says otherwise. `RETENTION_ENABLED` is off, and that
default is not timidity: an issued forecast is the record of what was claimed
and when — the thing the append-only guard exists to keep honest — and a
platform that prunes it because nobody chose a policy has quietly chosen one.

It matters because nothing else deletes anything. `admission()` caps the series
in one run; nothing caps the sum of every run ever made, and the store of
record has a ceiling. `GET /api/health/storage` (metrics token) says what is
stored and which tables hold it; `GET /api/forecasts/retention` says which runs
a pass would remove. Both answer while retention is switched off, which is the
point — the way to choose a policy is to see what it would do.

Three protections hold whatever the limits say: a run that has not finished, the
run the dashboard is showing, and any run a saved scenario refers to are never
removed. Deletion goes through the same `delete_run` a person clicking delete
uses, so a sweeper cannot leave behind what a hand-deletion would not.

## Recovery — "can a new instance pick up where the lost one stopped?"

The database is backed up; the disk next to it was not. A run pins the dataset
version it read and an export is the file a customer was given, so a restored
database that names files no disk holds can neither reproduce a forecast nor
hand back what was issued. With `STORAGE_BUCKET` set, every dataset version and
every issued export is copied to `artifacts/<sha256>` within
`ARTIFACT_PUSH_SECONDS` of being made. The digest is the identifier
(`sha256:…`, also sent as `X-Content-SHA256` beside `X-Export-Id` on every
export), so the same bytes are stored once and a copy can never be mistaken
for different bytes.

The bucket and the database forget together. A copy nothing in the database
refers to any more is marked released and deleted only after
`ARTIFACT_RELEASE_GRACE_DAYS`; set that longer than the database's backup
window, so a database restored from its oldest backup still finds every file it
names. A copy that becomes referenced again — that restore — is reclaimed.

`GET /api/health/storage` reports the same check as the drill below:
`artifacts.recoverable` is true only when a bucket is configured and holds
every file the database refers to.

```bash
# On the old instance, or any time: exit status 1 unless everything is copied
python -m app.recovery check
python -m app.recovery push
```

```bash
# On the new instance: the restored database, the same STORAGE_* settings
python -m app.recovery restore
python -m app.recovery reproduce RUN_ID
```

`restore` fetches every referenced file this disk lacks and checks each against
its digest before writing it. It never writes over a file that is there,
so a version that changed under a pinned run is reported, not papered over.
`reproduce` runs a completed forecast again from its pinned version and
compares it with the points stored when it was issued; the engine is
deterministic, so anything beyond a relative difference of 1e-9 fails it.
Nothing has to be restored first: a run whose pinned version is missing fetches
it before reading it, and `GET /api/exports/files/{export_id}` serves an issued
export byte for byte, fetching it if it has to.

## Metrics — `GET /api/health/metrics`

Prometheus text exposition, no dependency. Request counts and latency
histograms **per route template** (never per URL — that is one timeseries per
UUID), cache hit ratios, breaker states, rate-limit and shed counters, and
forecast run outcomes and durations. Label cardinality is capped per metric:
past the cap the excess folds into a single series whose labels all read
`overflow`, so the totals stay true even when the breakdown stops being
useful.

Scrapes need `Authorization: Bearer $METRICS_TOKEN`. In production an unset
token means every scrape is refused — the endpoint describes every route this
deployment serves and how often each one fails, which is not something to
serve openly by accident — and the startup log says so once. Outside
production it is optional and the endpoint is open.
