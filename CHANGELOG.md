# Changelog

This file lists changes in terms users and operators notice. v1 (Flask) is documented in the
[README](README.md) and [docs/OPERATIONS_V1.md](docs/OPERATIONS_V1.md); this file covers v2.

## Unreleased: v2.3.0

More signal. Two new source types (off by default), priority badges, grouping and collection feed
links. See the [user guide](docs/USER_GUIDE.md#the-inbox) and the
[administrator guide](docs/ADMIN_GUIDE.md#vulnerability-sources-kev-and-nvd).

### Milestone 7: more signal

- New source types, each with an instance switch under Instance settings, Features: **CISA Known
  Exploited Vulnerabilities** and the **NVD CVE API**. The optional `NVD_API_KEY` (or
  `NVD_API_KEY_FILE`) raises NVD's request rate.
- KEV is polled for the whole instance once it is switched on, even with no subscription,
  because its catalog drives the badges of every workspace.
- The inbox shows **Actively exploited (KEV)** and severity badges, and **Highest priority
  first** orders by score plus a bonus (KEV 10; critical 5, high 3, medium 1). An hourly sweep
  keeps the bonus current for the last 90 days of articles.
- **Also reported by N sources** marks the same page address or CVE/GHSA id reported by other
  sources in the last 30 days. Nothing is hidden or merged.
- Collection owners can create private **feed links** for a collection: titles, links, source
  labels, dates and client notes, never comments. They stop when revoked, on hand-over or delete,
  when the creator loses the owner or admin role, or when collections are switched off.
- `manage.py check_adapters --live` and the weekly "Live adapter check" workflow now cover KEV and
  NVD and fail on unreadable records, an empty KEV catalog or an empty NVD window. KEV and NVD
  field names stay **not verified against the live service** until its first green run; the
  fixtures are hand-built until then.
- New table `articles_vulnerabilityinfo`; run `migrate` when upgrading.

## Unreleased: v2.2.0

Email digests. Off by default: an administrator turns them on under Instance settings, Features
(they also need collections). See the [user guide](docs/USER_GUIDE.md#digests-and-contacts) and
the [administrator guide](docs/ADMIN_GUIDE.md#digests).

### Milestone 6: email digests

- Contacts: an address book per workspace of people who need no account. A digest sends the new
  articles of chosen collections to chosen contacts, on a schedule (by hand, daily, weekly or
  monthly, in the digest's time zone).
- Two modes: review (the default) makes a draft that an owner or admin approves, and automatic
  sends at once. In a draft you untick articles, reorder them, edit the introduction, see the
  email as recipients will, send yourself a test, skip the period or approve. Approve and Send
  now never queue twice. A digest never sends the same article twice. Approve is refused when the
  draft changed since the page was opened, and Send now asks for confirmation first.
- An email holds at most 200 articles: a busy period takes the oldest 200 and the rest go in the
  next run. The first run of a new digest takes the articles already saved, up to 200.
- Unticking a recipient or deleting a contact keeps the delivery history and the daily email
  count (a deleted contact's address is blanked). Deleting a digest still removes its rows, so
  they stop counting toward the day. Re-adding a deleted contact forgets its unsubscribe.
- Subject and introduction accept `{contact_name}`, `{period}` and `{count}`. Optional article
  summaries (first 300 characters of plain text). Workspace branding: name, colour, footer and
  logo. Internal comments and upstream HTML are never emailed.
- Every email goes through an outbox: sent from the instance address as "<brand> via RSSPhaser"
  with Reply-To set to an owner or admin, retried up to three times (after 2, 10 and 30
  minutes), within a rolling per-minute budget (`digest_emails_per_minute`, 60). A row stuck
  mid-send is held as "needs review" and never re-sent automatically; an administrator closes it
  as sent or failed under Outbound emails in the admin.
- Every email has an unsubscribe link and one-click `List-Unsubscribe` headers. The link needs no
  sign-in, never expires and works while digests are off. There is no way to subscribe again in
  this version.
- Administrators: new switches `digests_enabled`, `digest_sending_paused` and a per-workspace
  "Digests paused"; new quotas (500 contacts and 20 digests per workspace, 50 recipients per
  digest, 500 digest emails a day); retention of the email log (180 days) and of finished runs
  (730 days); an "Email queue" section on the health page and two alerts, "Digest emails need
  review" and "Digest emails are failing". Optional `DIGEST_EMAIL_*` settings send digests through
  another SMTP account; each one left out uses its `EMAIL_*` twin. Pausing a workspace's digests
  and closing a held email are recorded in the audit log.
- A user who owns digests cannot be deleted in the admin until they are transferred or deleted,
  as with collections.
- The data export is now format version 3: it adds contacts and digests (with recipients and
  their unsubscribed state, and the number of runs) for workspaces the user owns or administers.
  The sending log is not included.
- Not in this version: bounce handling, a "view in browser" link, resending a past digest to a
  new contact, and instance-wide branding defaults.

## Unreleased: v2.1.0

Collections. Off by default: an administrator turns them on under Instance settings, Features.
See the [user guide](docs/USER_GUIDE.md#collections) and the
[administrator guide](docs/ADMIN_GUIDE.md#collections).

### Milestone 5: collections

- Save inbox articles into named collections, one by one or in bulk. A collection has a client
  note per article (may go into digests later) and internal comments (never emailed).
- Roles: owners and admins of the workspace own a collection, members edit it, and people it is
  shared with are viewers or editors. Everyone else gets "not found".
- Remove an article with a 24-hour undo. Reorder, move between collections and add an article by
  link (20 per 10 minutes, through the safe HTTP client).
- Auto-save rules put new inbox items that match wordlists into a collection; "Apply to last 7
  days" runs one on past items (10 per 10 minutes).
- Share with another user, change the role, stop sharing, or hand the collection over (an email
  goes to both users). These are recorded in the audit log.
- New quotas: 100 collections and 50 auto-save rules per workspace. The `collections_enabled`
  switch is off by default; while off, every collection address answers 404 and rules do not run.
- A user who owns collections cannot be deleted in the admin until they are transferred or
  deleted. The user list no longer has a bulk delete action.
- The data export is now format version 2: it adds each workspace's collections (with the user's
  own comments and the number of shares) and the collections shared with the user.

## Unreleased: v2.0.0

RSSPhaser v2 is a multi-user rewrite on Django. It runs next to v1 and is not released yet.
Guides: [operator guide](docs/OPERATIONS_V2.md), [administrator guide](docs/ADMIN_GUIDE.md),
[upgrading from v1](docs/UPGRADING_FROM_V1.md), [user guide](docs/USER_GUIDE.md),
[privacy data map](docs/security/privacy-data-map.md),
[threat model](docs/security/threat-model.md). For developers:
[architecture](docs/ARCHITECTURE.md) and [adapter guide](docs/ADAPTERS.md).

### Milestone 4: release candidate

For people who move from v1 and who release v2.

- Import a v1 installation with `deploy/import-v1.sh import <dump> <owner> [--dry-run]` (dry run first). The same script has a
  `compare` subcommand for the staging trial. The report lists the label of each placeholder.
  The dump is restored into a throwaway MariaDB container that the script removes on every exit;
  the production database container is never touched. Every v1 source becomes one subscription
  (a deleted source, or one whose address v2 rejects, becomes a disabled placeholder that keeps
  its matches), v1 keywords go into the general wordlist (invalid ones are skipped and counted),
  matches keep their identifiers and times, and the administrator becomes the legacy feed user.
  Imported inbox items show no matched terms. Running it again duplicates nothing. v1's
  retention value of 0 (= off) is not imported.
- Retention values (days and item limits) must be at least 1; 0 is refused, because it would
  empty every inbox at the next clean-up.
- `manage.py compare_v1` compares the items v1 and v2 matched in a time window, for the staging
  trial. Identifiers near the window edges are listed apart and need a check by hand. It always
  exits 0; the go/no-go checklist judges the result.
- The old v1 paths `/login`, `/logout`, `/sources` and `/keywords` redirect (302) to their v2
  pages. `/logout` does not sign out on a plain GET.
- Load test: `seed_load_test` (refuses to run when real users exist; `--remove` cleans up),
  `benchmark_poll` and `benchmark_pages` check the polling and page budgets. Numbers so far come
  from the development container, not the reference host.
- Release workflow for `v2.*` tags: images for amd64 and arm64 with an SBOM (software bill of
  materials) and provenance; `latest` only for tags without a dash. The image carries
  `/app/THIRD_PARTY_NOTICES.txt`, and CI scans it with Trivy (a critical finding with a fix
  fails the job). Nothing is tagged or published yet.
- New guides: upgrading from v1 (with the go/no-go checklist, switch-over and rollback), user
  guide, adapter guide and architecture. A test checks that every environment variable the code
  and `compose.v2.yml` read is shown in `.env.v2.example`.

### Milestone 3: administration, security and operations

For people who run and manage an instance.

- Invite users by email, or by a one-time link when email is not set up. Links work once and
  last 3 days; a lost one is replaced with the user list's "New invitation link" action. Sign-up stays closed.
- Second factor (authenticator app plus 10 recovery codes), required for every administrator and
  optionally for everyone. A lost app is reset by an administrator, or from the server with
  `manage.py reset_second_factor` when the only administrator lost it. Failed codes are audit-logged.
- Account settings: change email (the old address stays until the new one is confirmed), see and
  end your sessions, and download all your own data as a JSON file.
- Audit log of security-relevant actions (sign-ins, password and second-factor changes,
  invitations, deactivations, deletions, role changes, settings changes, feed links, exports), with client IP address,
  kept 365 days by default.
- Limits on expensive actions and failed sign-ins, and quotas per workspace and user (subscriptions,
  wordlists, terms, feed links), set in the admin.
- Admin actions: deactivate users (ends their sessions and revokes their feed links; unticking
  "Active" on the user's page does the same), reactivate them (feed links
  stay revoked), and send a test email to yourself.
- Instance health page at `/admin/health/`: scheduler heartbeat, failing sources, backup status.
- Invitation, alert and test emails share one sender and carry the `[RSSPhaser]` subject prefix.
- Email alerts to administrators when polling stalls, a source fails 5 times in a row, or
  backups fail, are older than 48 hours or never ran: one email when raised, a daily reminder, one when
  resolved.
- Optional `/metrics` for Prometheus, off unless `METRICS_TOKEN` is set (including flags for
  overdue polling and failing backups).
- Database backups: a `backup` compose profile that dumps at start and then daily at 02:15 UTC,
  and keeps 14 copies, with status files that the health page reads once you set
  `BACKUP_STATUS_DIR=/backups`.
- Hardened containers: read-only file system, no extra privileges, no Linux capabilities,
  process and memory limits, images pinned by digest.
- JSON log lines with a request identifier (gunicorn's access lines are text and end with it); feed tokens and account keys in addresses are hidden in logs.
- New guides and examples: operator guide, administrator guide, privacy data map, nginx example
  with a maintenance page, and a documented `.env.v2.example`.

### Milestone 2: multi-user core

For people who use the site.

- Every user has a personal workspace; pages of other people's workspaces answer "not found".
- Wordlists with literal matching (whole word or contains, include or exclude), a general list per workspace
  and a 7-day preview before saving.
- Sources: RSS and Atom feeds (with feed discovery from a web page address), GitHub security
  advisories, OPML import and export. Sources are shared between workspaces and fetched once.
- A scheduler that polls on a schedule, backs off after failures and keeps old data in check
  with retention settings.
- A safe fetcher that refuses private and internal addresses, checks every redirect and caps
  the download size.
- An inbox of matched articles with read and dismiss marks, and private feed links (several per
  user, revocable) to read the inbox in a feed reader. The old `/feed.xml` address keeps working
  for the user chosen in the instance settings.
- Starter packs of sources and wordlists.

### Milestone 1: Django foundation

- New Django project with locked, hash-checked dependencies and tests on SQLite, MariaDB and
  PostgreSQL.
- Settings only from environment variables, with `*_FILE` variants for secrets; start-up
  refuses the example secrets.
- First administrator created on first start from `ADMIN_*` variables (a v1 bcrypt password hash
  is accepted).
- Sign-in with username or email through django-allauth; the admin signs in the same way.
- Container image and `compose.v2.yml` stack with MariaDB, health and readiness endpoints, and a
  strict Content Security Policy.

### Known limits

- The load test has not run on the reference host yet.
- No outbound HTTP proxy support, and no credentials inside feed addresses.
- DNS lookups are outside the 60-second fetch deadline.
- Host-specific NAT64 prefixes are not detected by the private-address check.

Details and workarounds: [operator guide](docs/OPERATIONS_V2.md#limits-to-know-about).
