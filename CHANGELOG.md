# Changelog

This file lists changes in terms users and operators notice. v1 (Flask) is documented in the
[README](README.md) and [docs/OPERATIONS_V1.md](docs/OPERATIONS_V1.md); this file covers v2.

## Unreleased: v2.0.0

RSSPhaser v2 is a multi-user rewrite on Django. It runs next to v1 and is not released yet.
Guides: [operator guide](docs/OPERATIONS_V2.md), [administrator guide](docs/ADMIN_GUIDE.md),
[privacy data map](docs/security/privacy-data-map.md),
[threat model](docs/security/threat-model.md).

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

- No outbound HTTP proxy support, and no credentials inside feed addresses.
- DNS lookups are outside the 60-second fetch deadline.
- Host-specific NAT64 prefixes are not detected by the private-address check.

Details and workarounds: [operator guide](docs/OPERATIONS_V2.md#limits-to-know-about).
