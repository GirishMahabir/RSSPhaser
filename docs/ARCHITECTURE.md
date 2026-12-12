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
| `library` | Collections of saved articles, behind the `collections_enabled` switch. See below. |
| `digests` | Contacts and digests: schedules, drafts and their review, the outbox that sends the emails, unsubscribe links, and the health of the email queue. Behind the `digests_enabled` switch (and `collections_enabled`). See below. |
| `legacy_v1` | Reading a restored v1 database, the import, the comparison, and the redirects of old v1 paths. See [UPGRADING_FROM_V1.md](UPGRADING_FROM_V1.md). |
| `loadtest` | Seeding and benchmarks for the budgets in the design. It is installed in every instance. |

Direction of use: `sources` builds on `articles`, `filtering` and `core`; `articles`, `feeds`
and `legacy_v1` build on `sources` services where they need them. The import reuses the
pipeline's article helpers and the source services instead of copying them.

`library` builds on `sources`, `articles`, `filtering` and `core`, and is used by `sources` (the
pipeline runs `library.autosave.save_by_rules`; retention reads `library.models`) and by `articles`
(the inbox saves through `library.items` and its forms, permissions and view helpers). The
packages depend on each other, but no module imports in a circle: `library` must never import
`sources.pipeline`, `sources.retention` or `articles.services` and `articles.views`, which import
`library`.

## The library app

Models: `Collection` (owned by a workspace), `CollectionShare` (a user and a role, viewer or
editor), `SavedArticle` (an article in a collection, with the client note, how it came there,
its position and `removed_at`), `Comment` (internal, a separate model so that no digest query can
reach it) and `AutoSaveRule`.

| Module | Job |
|---|---|
| `permissions.py` | The one access rule: `role_for` and `collection_role_or_404` (a stranger or too low a role gets 404), and `collections_for(user, minimum)`. Workspace owners and admins are owners, members are editors, others have their share's role. |
| `services.py` | Create, rename and delete collections; the lists with item counts; the quota check. |
| `items.py` | `save_article`, the one save path for manual saves, rules and links (position, revival, the `article.saved` event); notes, order, soft remove and undo (`UNDO_WINDOW`, one day), move, comments. `live()` is the one definition of "not removed". |
| `by_link.py` | Fetches one page through the safe HTTP client (`make_client`) and stores it as an article of one instance-wide source of kind `link` that no subscription uses, so it is never polled. |
| `autosave.py` | Creates rules and evaluates them: `save_by_rules` is called by `sources/pipeline.py` inside the poll's transaction; `apply_to_recent` runs one rule over 7 days. |
| `sharing.py` | Share, change role, unshare and transfer. All four are audit actions; a transfer also emails both users after the commit and deletes the old owner's rules for the collection. Only an owner of the collection reaches these. |
| `views*.py`, `view_helpers.py`, `forms.py`, `urls.py` | Thin views under `w/<slug>/collections/`; `view_helpers.py` holds what they share (load a collection with the viewer's access, render the detail page, redirect to a section, report errors). Templates are in `templates/library/`. |

Rules of the design:

- With `InstanceSettings.collections_enabled` off, the access helpers raise 404 and
  `save_by_rules` does nothing.
- Retention (`sources/retention.py`) deletes removed rows after the undo window and never
  deletes an article a collection holds (`SavedArticle.article` is `PROTECT`).
- The personal data export (`accounts/export.py`, format version 3) carries a user's
  collections, their own comments and the share counts, and, for workspaces the user owns or
  administers, their contacts and digests (never the outbox).
- `UserAdmin` refuses to delete a user whose personal workspace owns collections, because the
  collections and their shares would go with it.

## The digests app

Models: `Contact` (a person in a workspace's address book, never a user), `Digest` (collections,
recipients, schedule, mode, subject and intro), `DigestRecipient` (a contact on a digest, with
`unsubscribed_at`), `DigestRun` (one edition: a draft, queued, done or skipped), `DigestRunItem`
(a snapshot of an article, never a foreign key to the article, so retention can delete it) and
`OutboundEmail` (one email to one recipient of one run: the outbox row; its recipient link is
`SET_NULL`, so unticking a recipient or deleting a contact keeps the row as history and as part of
the day's quota).

| Module | Job |
|---|---|
| `schedule.py` | Pure date arithmetic: when a digest is next due (in its own time zone) and how to say it in words. |
| `services.py`, `contacts.py` | Create, update, turn on and off and delete digests and contacts; the quota and ownership checks; `schedule_words`; `collection_leaving`, the receiver that takes a leaving collection off its digests. |
| `runs.py` | The life of a run: `freeze` (snapshot the new articles, or add them to a pending draft: at most `MAX_ITEMS_PER_RUN`, oldest first, the window ending at the last one taken), `approve` (refuses a draft whose `items_state` differs from the one reviewed), `skip`, `send_now`, the edits of a draft, and `queue` (one outbox row per subscribed recipient). One lock order: digest row, then run. |
| `notify.py` | Emails to the owners (a draft waits, a reminder after 48 hours, a draft held by the daily limit). The owner-or-admin rule is `WorkspaceMember.MANAGER_ROLES`. |
| `due.py` | The scheduler's side: freeze the due digests and ask for review or approve. One digest that fails is logged and still gets its next run time, so it cannot stop the others. |
| `message.py` | The one place a digest becomes an email. The preview, the test send and the outbox all call `build`. |
| `unsubscribe.py` | The signed token and address of the unsubscribe link. |
| `outbox.py` | Claim a row with a conditional update, send it, retry (up to 4 attempts, after 2, 10 and 30 minutes) or fail. A row stuck in `sending` for 15 minutes becomes `needs_review` and is never re-sent. A rolling one-minute budget (`digest_emails_per_minute`) limits the rate. Times are read when they happen. `resolve_held` closes rows held for review. |
| `jobs.py` | The two scheduler jobs on the separate `mail` executor: `run_digests` every 60 seconds and `run_outbox` every 30 seconds. Both run only on the lease holder and only while digests are on. |
| `permissions.py` | The access rule: `InstanceSettings.digests_on` (digests need collections too), owner or admin of the workspace, else 404; the object-in-scope lookups. |
| `admin.py` | The read-only page of emails held for review (masked address) with audited "Mark as sent" and "Mark as failed" actions. |
| `views.py`, `views_contacts.py`, `views_runs.py`, `views_public.py`, `view_helpers.py`, `forms.py`, `urls.py`, `urls_public.py` | Thin views under `w/<slug>/digests/`; the public unsubscribe page lives in `views_public.py`. Templates are in `templates/digests/`. |

Rules of the design:

- Mail has its own thread pool (the `mail` executor), apart from the polling threads.
- `library` never imports `digests`. A collection that is deleted or handed over sends the
  `collection_leaving` signal, which `DigestsConfig.ready` connects to
  `services.collection_leaving`. Either app can be removed without the other.
- `core/health.py` reads the outbox: `emails_pending`, `emails_failed_recent` and
  `emails_needs_review`, which the admin page and the alerts share.
- Digest mail uses the `digests` mailer alias; notices to owners use the default one. Both go
  through `core.mail.send`, the one send path.
- Retention (`sources/retention.py`) deletes finished outbound emails and finished runs by age.

## Vulnerability facts and priority

- **The facts table.** `articles.models.VulnerabilityInfo`: one row per CVE or GHSA id, with the
  KEV date and ransomware flag, NVD severity and score, and GitHub severity. It holds public data
  only, is never pruned, and is written through one store, `articles/vulnerabilities.py`
  (`record_severities`, `replace_kev_catalog`, `facts_for`), which normalizes ids with
  `sources.content.normalize_identifier`. The pipeline writes the facts of a poll in the same
  transaction as its items.
- **Instance-wide KEV polling.** `SourceAdapter.polled_without_subscription` makes the scheduler
  create and poll the KEV source while its switch (`adapter_cisa_kev_enabled`) is on, with no
  subscription. This is a deliberate amendment of "sources are fetched only for subscriptions":
  the catalog is shared, public and the input of every workspace's badges.
- **Badges and bonus.** `articles/priority.py` is the one rule: `signals_for` (badges) and
  `bonus_for` (`KEV_BONUS` 10, `SEVERITY_BONUS` 5/3/1/0). The pipeline stores the bonus on
  `Article.signal_bonus`; the inbox orders by score plus bonus.
- **The priority sweep job.** `run_priority` in `run_scheduler.py`, hourly, lease holder only,
  calls `priority.refresh_bonuses`: facts move after an article is stored, so it recomputes the
  bonus of articles fetched in the last 90 days, in batches of 1000, and stores the changed ones.
- **Read-time grouping.** `articles/grouping.py` computes "also reported by" when a page is
  built, from one bounded read (the newest 5000 items matched in the last 30 days of the
  workspace); nothing is stored. Two items group on the same canonical URL or CVE/GHSA id from
  different sources; an article with more than 3 ids groups by URL only.
- **Collection feed scope.** A `FeedLink` has a scope, inbox or collection
  (`feeds/models.py`). `feeds/views.py` serves a collection link through the same response
  helper as an inbox link, with `builder.build_collection_rss`: title, link, source label, date
  and client note only. `feeds.services.resolve` re-checks on every request that collections are
  on and the creator still holds a manager role. `feeds.services.revoke_collection_links`
  receives the library's `collection_leaving` signal (hand-over and delete), so the library does
  not call `feeds` to clean up. Owners create links from the collection page
  (`library/views_feeds.py`).

## The polling pipeline

1. **Scheduler tick** (`sources/scheduler.py`, `Runner.tick`), every 30 seconds: renew the lease;
   if this process holds it, list the sources that are due (enabled subscription or an
   instance-wide kind (KEV), `next_poll_at` reached, adapter not switched off, not already in
   flight) and give each to a thread pool of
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
alert check every 5 minutes, the priority sweep every hour (see above), a daily clean-up at 03:15 UTC (`sources/retention.py`, plus
expired sessions), and the two mail jobs on the `mail` executor (see the digests app).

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
- `VulnerabilityInfo` (the `articles` app; see Vulnerability facts and priority).
- `Collection`, `CollectionShare`, `SavedArticle`, `Comment` and `AutoSaveRule` (the `library`
  app).
- `Contact`, `Digest`, `DigestRecipient`, `DigestRun`, `DigestRunItem` and `OutboundEmail` (the
  `digests` app).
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
