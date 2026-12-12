# Turning on Google sign-in

Production requires sign-in. With `APP_ENV=production` the API refuses to
start unless `AUTH_ENABLED=true`, `AUTH_REQUIRE_APPROVAL=true`, and either
`SUPABASE_URL` (a `https://<ref>.supabase.co` project, whose published key set
verifies tokens) or `SUPABASE_JWT_SECRET` is set. Development and test
deployments still default to `AUTH_ENABLED=false`, which is where to prove the
Google sign-in flow before the production rollout.

## 1. Supabase

Dashboard → **Authentication → Providers → Google**:

1. Create an OAuth client in Google Cloud Console (*APIs & Services →
   Credentials → OAuth client ID → Web application*).
2. Add Supabase's callback as an authorised redirect URI. Supabase shows the
   exact URL on the provider page — it is
   `https://<project-ref>.supabase.co/auth/v1/callback`.
3. Paste the client ID and secret into Supabase, and enable the provider.

Then **Authentication → URL Configuration**: add the Vercel site URL, and
`https://<your-vercel-domain>/dashboard` as a redirect URL. Sign-in fails with
a redirect error if this is missed.

## 2. Vercel

Project → Settings → Environment Variables:

| Name | Value |
| --- | --- |
| `NEXT_PUBLIC_SUPABASE_URL` | `https://<project-ref>.supabase.co` |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | the project's **anon / publishable** key |

The anon key is designed to be public and ships in the browser bundle. The
**service_role** key must never appear here — it bypasses every access rule
Supabase has.

Redeploy for the variables to take effect.

## 3. EC2

In the backend environment (`deploy/aws/.env.production` or wherever the
compose file reads from):

```
AUTH_ENABLED=true
SUPABASE_URL=https://<project-ref>.supabase.co
# Only if the project signs with HS256. Newer projects publish a key set and
# need nothing here — the token's own header says which is in use.
SUPABASE_JWT_SECRET=<project JWT secret>
```

Optional, and worth setting:

```
# Only these domains may sign in. Empty means any Google account at all.
AUTH_ALLOWED_EMAIL_DOMAINS=yourcompany.com
# Individual addresses admitted whatever the domain rule says.
AUTH_ALLOWLIST=contractor@example.com
```

Then redeploy: `sudo /opt/forecast/deploy/aws/update-backend.sh`

## 4. Prove it, in this order

```bash
# Still open, and must stay open — the redeploy script polls it
curl -fsS http://<host>/api/health

# 401 — update-backend.sh checks this after every rollout
curl -s -o /dev/null -w '%{http_code}\n' http://<host>/api/datasets

# With a real token from the browser (Application → Local Storage → the
# supabase auth key → access_token)
curl -s -o /dev/null -w '%{http_code}\n' \
  -H "Authorization: Bearer <token>" http://<host>/api/datasets
```

Prove sign-in in the browser on a development deployment before the
production rollout: a misconfigured redirect locks everybody out, and with
production refusing to run open there is no way back in but fixing the
configuration on the box.

## What is not done yet

The origin is still plain HTTP and publicly reachable. Until CloudFront is in
front of it, tokens cross the internet in clear text and the box answers anyone
who knows its hostname. Auth is worth having before that lands, but it is not
a substitute for it.

---

# Approving people

Anyone can sign in with Google. Nobody gets in until an administrator says so.

A new account lands as `pending`, an email goes to `AUTH_ADMIN_EMAILS` with an
**Approve** and a **Reject** link, and until one is clicked that person sees a
"waiting for approval" screen rather than the app. The API refuses their
requests with 403 for the same reason, so the wait is not something the browser
is politely observing.

The links carry their own authority — signed with `CREDENTIAL_SECRET_KEY`, they
name one account and one decision and expire after
`AUTH_APPROVAL_LINK_TTL_HOURS` (a week by default). No session is needed to use
one, which is the point: approving from a phone should not mean signing in
first.

```
AUTH_ADMIN_EMAILS=you@gmail.com
AUTH_REQUIRE_APPROVAL=true
PUBLIC_API_BASE_URL=https://<the API's public address>
```

`PUBLIC_API_BASE_URL` is where the links point. Get it wrong and the mail
arrives with links that go nowhere.

Administrators are approved on sight — otherwise the first one would be waiting
on themselves.

## Sending the mail, for nothing

Plain SMTP, so any of these work without a code change:

| | Free allowance | Notes |
| --- | --- | --- |
| **Gmail** | free | Needs 2-factor on the account, then an [App Password](https://myaccount.google.com/apppasswords). `smtp.gmail.com:587`. Simplest if the mail is going to your own inbox. |
| **Brevo** | 300/day | Real sending domain, better deliverability |
| **Resend** | 3,000/month | Needs a verified domain for anything but test sends |

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USERNAME=you@gmail.com
SMTP_PASSWORD=<the 16-character app password, not your Google password>
SMTP_FROM=you@gmail.com
SMTP_STARTTLS=true
```

If mail is not configured, or sending fails, the request is still recorded —
`GET /api/auth/pending` lists everyone waiting, for administrators. A mail
server being down delays access; it does not lose the request.

---

# Secrets from Infisical

Set these four and every other setting is read from Infisical instead of the
environment:

```
INFISICAL_CLIENT_ID=<machine identity client id>
INFISICAL_CLIENT_SECRET=<machine identity client secret>
INFISICAL_PROJECT_ID=<project id>
INFISICAL_ENVIRONMENT=prod        # optional, defaults to prod
INFISICAL_SECRET_PATH=/           # optional, defaults to /
INFISICAL_HOST=https://app.infisical.com   # optional, or your own instance
```

These four stay in the environment and have to: a secret manager cannot hold
the credential used to reach it. Create the machine identity under
**Access Control → Identities**, give it *Universal Auth*, and grant it read
access to the project.

Values from Infisical **override** anything already in the environment. It has
been made the source of truth, and a leftover variable on the box quietly
winning over the thing everyone is editing is the failure that costs an
afternoon.

Fetched once, at startup, before any setting is read — so a change in Infisical
needs a restart, the same as an environment variable did.

## Getting the values in

`secrets.env.example` is the whole list — every variable the backend reads,
with the non-secret ones already set. Copy it to `secrets.env` and fill in the
blanks. There are two ways in and neither is better:

**Paste it.** Infisical → your project → `prod` → *Add Secret* takes a whole
`.env` at once. Nothing to install, nothing to run.

On a deployment that is already running, do not retype the values — and do
not copy them out of a terminal either. Session Manager's browser shell
treats Ctrl-C as an interrupt, so a thirty-line paste is a fight nobody
should have. Point the script at the live file instead and let it do the
transfer:

```bash
export INFISICAL_CLIENT_ID=... INFISICAL_CLIENT_SECRET=... INFISICAL_PROJECT_ID=...
sudo -E python3 /opt/forecast/scripts/push_secrets.py /opt/forecast/.env
```

The `INFISICAL_*` lines in that file are skipped automatically — they are the
credential that opens Infisical and belong on the instance. Everything else
goes up exactly as the running service has it, which is also the only way the
values are guaranteed to match what currently works.

`CREDENTIAL_SECRET_KEY` is the reason to move rather than regenerate: every
connector credential in the database is encrypted with it, and a new one does
not re-encrypt them, it makes them permanently unreadable.

**Push it.** From your own machine, so the values go straight from your laptop
to Infisical and never touch a terminal, a log or a chat window:

```bash
export INFISICAL_CLIENT_ID=...
export INFISICAL_CLIENT_SECRET=...
export INFISICAL_PROJECT_ID=...      # the id in the project URL
python3 scripts/push_secrets.py secrets.env --dry-run  # checks the file
python3 scripts/push_secrets.py --check               # checks the identity
python3 scripts/push_secrets.py secrets.env           # sends them
```

`--dry-run` needs no credentials and no network. It refuses a file with a
blank where something load-bearing goes, and says what breaks if you push it
anyway — an empty `SMTP_PASSWORD` is mail that never arrives, an empty
`SUPABASE_JWT_SECRET` with sign-in on is 401 on every request. Both are
failures that surface hours later, in a container, as something else.

The script needs nothing installed — it uses the Infisical SDK if it happens
to be there and the HTTP API if it is not. `--check` exists because the
failure everybody hits is an identity created at the organisation and never
added to the project: the login succeeds and every read comes back empty.
Finding that out in one command beats finding it out from a backend that
quietly fell back to environment variables.

The project id is in the address bar with the project open:
`https://app.infisical.com/project/<THIS>/secrets/prod`, or under
**Project Settings → General**.

Then on EC2, put only the four bootstrap variables in `/opt/forecast/.env`
and restart:

```bash
sudo systemctl restart forecast
curl -s -H "Authorization: Bearer $METRICS_TOKEN" localhost:8000/api/health | grep secrets_source
```

`GET /api/health` reports `"secrets_source": "infisical"` or `"environment"`
to a signed-in user or a caller with the metrics token, so which one is in
force is answerable without a shell. Anonymous callers see `"hidden"`.

**If Infisical is unreachable** the app still starts, on whatever the
environment holds, and logs a warning. That is deliberate: a secret manager
being briefly down should not take a working deployment with it. The existing
production checks still refuse to start with a default credential key, so this
cannot silently degrade into an insecure install.

## Cost

Infisical Cloud has a free tier that covers this. Self-hosting is free
software but needs somewhere to run, which is not free — on the current
budget, use the cloud free tier.
