# RSSPhaser v2 architecture

This is a map of the code for developers. The reasons behind the big choices are in
[V2_DESIGN.md](V2_DESIGN.md) and the decision records in [adr/](adr/); this page says what is
where and how the parts fit. It was read from the code; nothing here was measured.

Words in short: a **workspace** is one user's space for subscriptions, wordlists and inbox; a
**subscription** ties a workspace to a **source**; an **adapter** is the code for one source
type; the **lease** is a row in the database that says which scheduler process may poll.

## The pieces at run time

`compose.v2.yml` runs these (details in the [operator guide](OPERATIONS_V2.md#the-services)):

- `db`: MariaDB.
- `migrate`: runs migrations and creates the first administrator, then stops.
- `web`: the site (gunicorn). It holds no state of its own.
- `scheduler`: one process (`manage.py run_scheduler`) that polls, writes a heartbeat, sends
  alerts and cleans up.
- `backup`: optional database dumps.

## The apps

The Python package is `rssphaser/`. Each app has its own models, services (the logic), views and
tests. Views stay thin and call services.

| App | Responsibility |
|---|---|
| `core` | What the whole instance needs: instance settings, the audit log, events, the scheduler lease, rate limits (`throttle`), quotas, the health report, alerts, metrics, outgoing mail (`mail`), logging, reading environment variables (`env`), the starter pack, the admin health page, `/healthz`, `/readyz`, `/metrics`. |
| `accounts` | Users, workspaces and members, invitations, the second factor, the account pages, the personal data export, `bootstrap_admin`, `reset_second_factor`. `permissions.py` holds the rule that a non-member gets a 404. |
| `filtering` | Wordlists and terms, and the matching engine (`engine.py`): pure Python, no database, no regular expressions. |
| `sources` | Sources and subscriptions, the adapters, the safe HTTP client, the polling pipeline, the scheduler's runner, retention, the 7-day preview, OPML, feed discovery, `run_scheduler`, `check_adapters`. |
| `articles` | Stored articles, recent items, inbox items and read marks; the inbox pages. `building.py` holds the helpers that turn an item into article fields. |
| `feeds` | Private feed links (only a hash of the token is stored), the RSS builder, and the legacy `/feed.xml`. |
| `legacy_v1` | Reading a restored v1 database, the import, the comparison, and the redirects of old v1 paths. See [UPGRADING_FROM_V1.md](UPGRADING_FROM_V1.md). |
| `loadtest` | Seeding and benchmarks for the budgets in the design. It is installed in every instance. |

Direction of use: `sources` builds on `articles`, `filtering` and `core`; `articles`, `feeds`
and `legacy_v1` build on `sources` services where they need them. The import reuses the
pipeline's article helpers and the source services instead of copying them.

## The polling pipeline

1. **Scheduler tick** (`sources/scheduler.py`, `Runner.tick`), every 30 seconds: renew the lease;
   if this process holds it, list the sources that are due (enabled subscription, `next_poll_at`
   reached, adapter not switched off, not already in flight) and give each to a thread pool of
   `FETCH_WORKERS` threads (default 5).
2. **Poll one source** (`sources/pipeline.py`, `poll_source`):
   - ask the source's adapter to fetch (outside any database transaction), with the safe HTTP
     client and the source's stored validators;
   - then, in **one transaction**: remember the new state (validators in their columns, the
     rest in the cursor); keep every item as a recent item; update articles that changed;
     match each new item against the rules of every active subscription of the source; create
     articles and inbox items for the matches (at most the flood guard's number per poll);
     record the source's health; schedule the next poll.
3. **Matching** (`filtering/engine.py`): each subscription's lists (general list if switched on,
   then attached lists) are compiled to a rule set, which looks for terms in title and text.
4. **Next poll** (`sources/scheduling.py`): the instance interval, at least the adapter's
   minimum, backed off after failures, at least the server's `Retry-After`, plus a little
   random jitter.
5. Every failure ends as an error result with a back-off; one source never stops the
   scheduler.

Sources are **shared**: two workspaces subscribing to the same address share one `Source`
row, which is fetched once. Each subscription then files its own inbox items.

Other jobs in `sources/management/commands/run_scheduler.py`: a heartbeat every 60 seconds, the
alert check every 5 minutes, and a daily clean-up at 03:15 UTC (`sources/retention.py`, plus
expired sessions).

## The scheduler lease

- `core/models.py` has a `SchedulerLease` row; `core/services.py` has `acquire_lease` and
  `release_lease`. A process may poll only while it holds the lease (renewed every tick, valid
  for 90 seconds).
- A second scheduler therefore stays idle, and takes over when the first stops. The alert check,
  the clean-up and the heartbeat also run only on the holder.
- On a signal the scheduler lets running polls finish and then releases the lease.
- Run one `scheduler` anyway: a second one adds nothing.

## The one health report

- `core/health.py`, `instance_health()`, reads the state and writes nothing: scheduler
  heartbeat and lease holder, last poll and whether polling is overdue, failing sources,
  backup status, whether email is set up.
- Three things use that same report, so they always agree: the admin page `/admin/health/`
  (`core/admin.py`), the email alerts (`core/alerts.py`) and the metrics (`core/metrics.py`).
- To add a check, add it to the report first, then show it in these three.

## Data in short

- `Source` (shared, one per distinct configuration) and `Subscription` (a workspace's use of a
  source, with its settings and attached wordlists).
- `Article` (stored match content, shared per source), `RecentItem` (a short-lived copy of every
  item the source showed lately, used for previews and for knowing what is still upstream) and
  `InboxItem` (a workspace's match, with matched terms and score).
- `KeywordList` and `Keyword`, per workspace; the general list is one of them.
- `InstanceSettings` (one row), `AuditEntry`, `Event`, `SchedulerLease`, `ThrottleCounter`,
  `AlertState`.
- The v1 tables are unmanaged models in `legacy_v1`. A database router sends them to the `v1`
  database alias (set only when `V1_DB_NAME` is set), refuses every write to them and keeps
  them out of migrations.

## Configuration

- Everything comes from environment variables, read in `rssphaser/settings.py`,
  `rssphaser/core/env.py` and a few places that read one variable themselves (such as
  `FETCH_WORKERS` in `sources/scheduler.py`). A secret may come from `<NAME>_FILE`.
- Every variable must appear in [`.env.v2.example`](../.env.v2.example). The test
  `rssphaser/core/tests/test_config_reference.py` reads those files as text and fails when one
  is missing.

## Where to add or remove a feature

- **A new source type:** write an adapter and register it. See [ADAPTERS.md](ADAPTERS.md).
- **A new setting from the environment:** read it in `settings.py` with the `env` helpers, add
  it to `.env.v2.example` with a comment (the reference test enforces it), and document it in
  the [operator guide](OPERATIONS_V2.md) when operators need it.
- **A new instance setting an administrator can change:** a field on `InstanceSettings` in
  `core/models.py`, a migration, and a place in `core/admin.py`; mention it in the
  [administrator guide](ADMIN_GUIDE.md#instance-settings).
- **A new page:** a view in the app's `views.py` that calls a service, a route in that app's
  `urls.py` (workspace pages live under `w/<slug>/` and use `member_workspace_or_404`), and a
  template in `rssphaser/templates/`. Every user-visible string uses translation.
- **A new scheduled job:** add it in `build_scheduler` in `run_scheduler.py`; if it writes
  shared data, make it run only on the lease holder like `run_alerts`.
- **A new alert:** add a rule to `core/alerts.py` that works from the health report, after
  adding what it needs to the report.
- **Removing the v1 import after the switch-over:** drop `rssphaser.legacy_v1` from
  `INSTALLED_APPS`, its `include` in `rssphaser/urls.py`, the router and `v1_database_config`
  in `settings.py`, the `v1_database_config` and `V1_DB_*` handling in `core/env.py`,
  `deploy/import-v1.sh`, the `v1db` service in `compose.v2.yml`, the import step in
  `.github/workflows/ci.yml`, and the `V1_DB_*` entries in `.env.v2.example`. Keep the
  `V1BCryptPasswordHasher` in `PASSWORD_HASHERS` until every administrator has signed in once
  (Django re-hashes the password at the next sign-in). Do this only after the rollback window
  has closed. **Not run here:** this list was read from the code, and removing the app was not
  tried.
- **Removing the load test:** drop `rssphaser.loadtest` from `INSTALLED_APPS`. `FETCH_WORKERS`
  stays, because the scheduler reads it.
