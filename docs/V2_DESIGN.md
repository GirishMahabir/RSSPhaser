# RSSPhaser v2 — Multi-user platform on Django (design and delivery plan)

Status: approved 2026-12-06 · Date: 2026-12-06 · Relation to `docs/IMPROVEMENT_PLAN.md`: its security findings stay valid inputs; this plan replaces its feature ordering where they overlap.

## 1. Context

- **Today:** single-administrator Flask app (~3,100 lines). It polls Really Simple Syndication (RSS)/Atom feeds, keeps entries that match literal keywords (no regular expressions), stores them in MariaDB and serves one public `/feed.xml`. The maintainer's production instance feeds Slack this way.
- **Requested outcome:** an open-source, self-hosted platform where:
  - an administrator invites users and runs the instance;
  - each user has their own sources, wordlists and private feed link ("pull link");
  - wordlists can be attached per source, not only globally;
  - more source types exist, starting with GitHub Security Advisories;
  - users save and organize articles into collections ("categories" in the original request), by hand or automatically through wordlist rules;
  - collections can be emailed to clients or partners, on demand or on a schedule.
- **Decisions taken by the maintainer (2026-12-06):**
  - rewrite on Django; MIT license;
  - invite-only accounts, self-sign-up switch later;
  - personal workspaces from day one, ready for team workspaces later;
  - per-source wordlists: "also apply my general list" switch, self-contained lists;
  - collections shared with chosen users; only the owner creates auto-save rules and digests;
  - per-digest choice of "review first" or "send automatically";
  - trial run on a separate staging host before switch-over;
  - sized for 10 users and 200 sources, load-tested at twice that.
- **Findings that shape the plan (verified while writing this design):**
  - The repository is public but has **no LICENSE file**: nobody else currently has a legal right to reuse it.
  - The paused-poll defect from the improvement plan (Phase 0) is still in the code: `app/scheduler.py:46` passes `next_run_time=None`, which APScheduler treats as "add the job paused", so only the first poll runs. Whether production is affected is not verified. v2 takes weeks, so v1 needs this fix now.
  - No tests, no Continuous Integration (CI), and no page listing matched articles (needed before anyone can save one).
  - Django 6.1.4 is current (released 2026-12-02, Python ≥ 3.12). It supports MariaDB ≥ 10.11 (compose runs 11.4) with `mysqlclient` as the recommended driver, and PostgreSQL ≥ 15.
  - Django's built-in Tasks framework (6.0+) ships no production worker; its documentation says production needs a third-party backend with a worker.
  - Django's documentation limits the admin site to an internal management tool, not a base for the whole front end.
  - Django 6.1 adds the `MAILERS` setting (several named mail backends), which replaces `EMAIL_*` settings in the release formerly numbered 7.0, now "Django 2028" (calendar versioning; from 2028 every release gets three years of fixes).
  - The v1 bcrypt password hash can be stored in Django as `bcrypt$<hash>` (`BCryptPasswordHasher`); Django re-hashes it with the preferred algorithm at next login, so the administrator keeps their password.
  - docs.github.com, cisa.gov, nvd.nist.gov and djangoproject.com were unreachable while writing this design; facts above come from the official packages on the Python Package Index (PyPI). Unconfirmed details are marked **confirm at build**.

## 2. Approach

- **Chosen:** rewrite on Django in the same repository; production moves through an import tool; v1 stays runnable as the rollback path.
- **Rejected:**
  - Evolve the Flask app: less migration work, but more hand-written account, email and administration code over time.
  - Application Programming Interface (API) plus a separate JavaScript front end: largest rewrite, and a JavaScript build chain raises the bar for contributors.
- **Guiding rules:**
  - Proven technology, no new datastore (no Redis); MariaDB stays the default.
  - Exactly one active scheduler (v1's guarantee, now enforced by a database lease).
  - Literal keyword matching only, so Regular expression Denial of Service (ReDoS) stays impossible.
  - New capabilities default to off or invite-only; small reversible steps; staging before production.
  - Build what 10 users need; design (and document) the path to more, without building it early.

## 3. Architecture

### 3.1 Runtime (docker-compose)

| Service | Role |
|---|---|
| `db` | MariaDB 11.4 (same image as v1), own container and volume; database `rssphaser_v2` |
| `migrate` | one-shot `manage.py migrate`; `web` and `scheduler` start only after it succeeds |
| `web` | gunicorn + Django 6.1; static files via WhiteNoise. Stateless (sessions and cache in the database), so more replicas are possible later |
| `scheduler` | `manage.py run_scheduler` (APScheduler 3.11). Separate thread pools ("fetch", "mail"; named executors verified) so a slow poll never delays digests. Holds a database lease, so a second scheduler stays idle. Writes a heartbeat every minute |
| `backup` (optional profile) | nightly `mariadb-dump` plus the `media` volume, 14 copies kept, into a volume |
| `mailpit` (development profile) | local Simple Mail Transfer Protocol (SMTP) test inbox; tool to confirm at build |

- Login rate-limit counters live in Django's database cache, so all web workers share them (django-allauth's limiter uses Django's cache — verified).
- Code uses the Object-Relational Mapping (ORM) only, no raw SQL, so PostgreSQL ≥ 15 also works; CI tests both databases.
- Django 6.1 now; move to 6.2, the next long-term support release in Django's numbering, when it ships (date to confirm).
- Configuration from environment variables (v1 names kept where they still apply: `DB_*`, `SECRET_KEY`, `ADMIN_USER` …); secrets may also come from `*_FILE` paths (Docker secrets).
- `PUBLIC_BASE_URL` (required): absolute links in emails and feeds built by the scheduler, where no web request exists to derive them from.
- Python: the newest version every dependency supports (Django 6.1 supports 3.12 to 3.15 — verified in its release notes); CI also runs the minimum, 3.12.
- MariaDB specifics: `utf8mb4` throughout; long values such as web addresses are indexed through a SHA-256 hash column, because MariaDB limits index key length; uniqueness of names people type uses a normalized key, so MariaDB (case-insensitive by default) and PostgreSQL behave the same.
- Container hardening (improvement plan S15): multi-stage image with no compiler in the final layer; non-root user; read-only root filesystem with a writable temporary area; `no-new-privileges`; dropped capabilities; memory limits; base images pinned by digest; `web` published on 127.0.0.1 by default, so only the reverse proxy faces the internet.
- Uploaded files (workspace logos) live in a `media` volume, included in backups.

### 3.2 Workspaces and ownership (decided 2026-12-06)

- `Workspace` (kind personal/team, name, slug, branding: display name, logo, accent color, email footer) and `WorkspaceMember` (user, role owner/admin/member).
- Every user gets a personal workspace at creation. v2.0 offers personal workspaces only; team workspaces switch on later with no data migration.
- **Owned by a workspace:** subscriptions, wordlists (including its general list), inbox items, collections, auto-save rules, contacts, digests, quotas, branding.
- **Owned by a user:** account, read and dismiss marks, feed links, second-factor devices, sessions.
- URLs carry the workspace (`/w/<slug>/…`); the workspace switcher stays hidden while a user has only one.
- "Collection owner" = the owning workspace (personal: its user; team, later: workspace owners and admins).
- Sources stay instance-wide: one fetch is shared by every subscribing workspace.

### 3.3 Django apps and key models

| App | Models (key fields) | Notes |
|---|---|---|
| `accounts` | `User(AbstractUser)`: email, display name, time zone · `Workspace`, `WorkspaceMember` (section 3.2) | custom user model from day one |
| `sources` | `Source`: kind, `config` (JavaScript Object Notation (JSON)), unique `fetch_key`, entity tag/Last-Modified, cursor, `next_poll_at`, interval, consecutive failures, health · `Subscription` (one per workspace and source): label, enabled, `use_general_list` (on), `keep_all_items` (off), keyword lists | shared fetching |
| `filtering` | `KeywordList`: workspace, name (`Workspace.general_list` is one-to-one) · `Keyword`: list, term (≤ 512), mode `word`/`contains`, kind `include`/`exclude`, weight (default 1), enabled | engine ported from `app/matching.py` |
| `articles` | `Article`: source, `dedup_id` (unique per source), `canonical_url`, `identifiers` (vulnerability and advisory identifiers), title, link (http/https only), sanitized Hypertext Markup Language (HTML), plain text, author, dates, `content_hash`, `withdrawn`, `extra` · `RecentItem`: source, text excerpt, kept 7 days · `InboxItem`: workspace, article, subscription, matched terms, score, matched time (unique per workspace and article) · `InboxMark`: user, item, read/dismissed times | `RecentItem` powers previews and backfill |
| `feeds` | `FeedLink`: user, workspace, label, SHA-256 hash of the token, scope (inbox; later one collection), last used, revoked | several labelled links per user |
| `library` | `Collection`: workspace, name, description · `CollectionShare`: collection, user, role viewer/editor · `SavedArticle`: collection, article, added by, via manual/rule/link, rule, `client_note` (may be emailed), position · `Comment`: saved article, author, text (internal, never emailed) · `AutoSaveRule`: workspace (must own the target), target collection, keyword lists, optional source scope, title or title + body, enabled | named `library` because `collections` clashes with Python's standard library |
| `digests` | `Contact`: workspace, name, email, organization · `Digest`: workspace, name, collections (owned by the workspace), schedule, mode, subject, intro, options, cursor, `next_run_at` · `DigestRecipient`: digest, contact, unsubscribed at · `DigestRun` + `DigestRunItem` (frozen snapshot) · `OutboundEmail`: run, recipient, status, attempts, error | outbox pattern |
| `core` | `InstanceSettings` (polling defaults, retention, quotas, feature switches, sign-up switch off, legacy feed, branding defaults) · `AuditLog` · `Event` (domain events) · `SchedulerLease` (holder, expiry) | |

- Collections are flat; one article can sit in several collections.

### 3.4 Ingestion pipeline (scheduler)

1. Every 30 seconds, pick sources whose `next_poll_at` has passed and that have an enabled subscription in an active workspace, oldest first.
2. Fetch each through its adapter with bounded concurrency (thread pool, as v1 `run_poll_cycle`).
3. Next poll = now + source interval (instance default 15 minutes; adapter minimum enforced; `Retry-After` honored; small random jitter). Failures back off exponentially up to 6 hours; health shows the reason.
4. Every fetched item is kept as a `RecentItem` excerpt for 7 days, for wordlist previews and "apply to the last 7 days".
5. Match per subscription: title first, then body text. Text and terms are normalized once (Unicode compatibility normalization (NFKC) plus case folding), so accented and non-Latin text matches reliably; this differs slightly from v1's lower-casing and is measured in the staging trial. On a match:
   - upsert `Article` by source + `dedup_id`; a changed `content_hash` updates it and flags "updated"; withdrawn advisories are flagged;
   - create the `InboxItem` (score = sum of matched term weights), run the workspace's auto-save rules, record a domain event;
   - Django's `bulk_create(ignore_conflicts=True)` returns no primary keys (verified), so ids are re-read by source + `dedup_id` in one query.
6. Flood guard: at most 200 new inbox items per source per poll (configurable); the rest are counted in source health.
7. Retention defaults: inbox 90 days or 5,000 items per workspace (v1 defaults); `RecentItem` 7 days; audit log 365 days; email log 180 days; digest run history (what was sent to whom) 2 years. Saved articles are never pruned; articles kept by a collection are protected.

### 3.5 Wordlist rules, per source (decided 2026-12-06)

- Wordlists are named, reusable and owned by a workspace (e.g. "Linux stack"). Each workspace has one **general list**; v1's keywords become it.
- Each subscription: attach any lists, plus the switch **"Also apply my general list"** (on by default = v1 behavior; off = only the attached lists).
- **Self-contained lists:** a list matches an item when one of its include terms matches and none of its own exclude terms does. An exclude term never cancels another list's match.
- The subscription keeps the item when any applied list matches. Stored matched terms = the include terms of the lists that matched.
- **"Keep every item"** per subscription (off by default) bypasses filtering, e.g. for the catalog of the US Cybersecurity and Infrastructure Security Agency (CISA). With no applied include terms and this option off, nothing matches and the source shows a warning.
- **"Test against the last 7 days"** on a list or a source: counts and sample matches before saving.
- Modes stay `word` and `contains`; each term carries a weight (default 1) as groundwork for priority ranking.
- Behavior change to flag: v2 matches on text extracted from HTML, not raw markup (fewer false hits on links and attributes). The staging trial (section 8) measures the difference before switch-over.

### 3.6 Source adapters

- Interface (`sources/adapters/base.py`): `kind`, a configuration form, `fetch_key(config)`, `fetch(source, http)` returning items, new state and status. Items are normalized as `NormalizedItem` (dedup id, title, link, HTML, text, author, published, identifiers, extra).
- Registry with Python entry points (`rssphaser.source_adapters`), so others can publish adapters as separate packages.
- Shared safe Hypertext Transfer Protocol (HTTP) client against Server-Side Request Forgery (SSRF): blocks private, loopback, link-local and cloud-metadata addresses, re-checked on every redirect (maximum 5); streams with a 10 MB cap; timeouts, retries with backoff, conditional requests.
- A new structured source looks back 7 days on its first poll, never its full history.
- Structured adapters put affected packages, products and severity into the matchable text, so wordlists work the same way on every source type.
- Feed discovery: a pasted website address is resolved to its feed through the page's `<link rel="alternate">` entries.
- Third-party adapter packages run with full trust: the operator installs them; nothing can be uploaded through the web interface.
- Delivery order:
  1. `rss`: port of v1 `_fetch`, `_entry_dedup_id`, `_entry_body`, `_struct_to_datetime` (`app/poller.py`). The dedup hash must stay byte-identical to v1.
  2. `github_advisories`: GitHub's Representational State Transfer (REST) API endpoint "List global security advisories". At least one filter (ecosystem or severity) required, to prevent floods. Filter, pagination and rate-limit details with and without a token: **confirm at build**. Optional instance token `GITHUB_TOKEN`. Dedup id = GitHub Security Advisory (GHSA) identifier. Built together with `rss` so the interface is not shaped around RSS only.
  3. `cisa_kev`: CISA's Known Exploited Vulnerabilities (KEV) catalog in JSON; dedup id = Common Vulnerabilities and Exposures (CVE) identifier; feed address **confirm at build**.
  4. `nvd`: National Vulnerability Database (NVD) CVE API 2.0, `https://services.nvd.nist.gov/rest/json/cves/2.0`, `lastModStartDate`/`lastModEndDate` windows of at most 120 days, at most 2,000 results per page, about 6 seconds between requests without an API key. Source: the `nvdlib` package documentation; **confirm at build** against nvd.nist.gov. Optional `NVD_API_KEY`.
  5. Later: Debian and Red Hat trackers (improvement plan F18).

### 3.7 Accounts, roles and administration

- django-allauth 65.x (MIT license; features verified in its package): login, password reset, Time-based One-Time Password (TOTP) second factor with recovery codes, login rate limits (`RATE_LIMITS`), session list with "sign out other sessions" (`usersessions`), and `is_open_for_signup()` wired to the instance sign-up switch (off).
- Invitation: the administrator creates the account; the user gets a set-password link (Django token; 3 days is Django's default validity — verified). Without email configured, the administrator copies the link.
- Second factor mandatory for instance administrators; optional for members (the administrator can require it for everyone).
- Roles: instance administrator (`is_staff` + `is_superuser`) and member; workspace roles (section 3.2); collection roles owner, editor, viewer.
- Administration in Django admin (`/admin/`, administrators only): users, invitations, instance settings, quotas, source health (query strings masked), audit log, email test. Administrators do not browse workspaces' content by default.
- Deleting a user requires transferring or deleting their collections and digests first; shares of a deleted collection end.
- Sessions and pages: 12-hour session; a password change ends other sessions (Django behavior); secure cookies behind the proxy (`SECURE_PROXY_SSL_HEADER`, `CSRF_TRUSTED_ORIGINS`); Cross-Site Request Forgery (CSRF) protection on; Django's built-in Content Security Policy (CSP); start-up refused with example secrets.
- Email-address changes need confirmation from the new address and notify the old one (allauth email flows; setting names to confirm at build).
- First-boot administrator variables are used once; afterwards accounts are managed in the app, and the operator guide says to remove those variables.
- No "log in as another user" feature, deliberately (privacy).
- Headers: HTTP Strict Transport Security (HSTS) on (Django's default is off — verified); frame denial and no-sniff (Django defaults — verified); `noindex`, so the app and feeds stay out of search engines.
- `SECRET_KEY` rotation without signing everyone out, through `SECRET_KEY_FALLBACKS` (verified).
- Per-user throttles on expensive actions: add by link, previews, test sends.
- Authorization: every query goes through one helper (`workspace_role_or_404`, `collection_role_or_404`). Tests prove a user gets "not found" on another workspace's objects (Insecure Direct Object Reference (IDOR) protection).

### 3.8 Feeds ("pull link")

- Per user: `/f/<token>/rss.xml`, newest first, capped at 200. Reuses the logic of v1 `build_feed_xml` (`app/feed.py`) with feedgen.
- Several labelled links per user (e.g. "Slack", "Phone reader"), each revocable on its own.
- Conditional requests: entity tag from the latest match time, so most reader polls get `304 Not Modified` without rendering.
- Tokens are hashed at rest, redacted from access logs, and served with `Referrer-Policy: no-referrer`.
- Legacy `/feed.xml`: serves the imported administrator's feed while `legacy_feed_user` is set. Item identifiers stay the v1 `dedup_id` values, so Slack does not re-post old items.
- Later: a feed link per collection, to share a collection with a partner.

### 3.9 Collections and auto-save

- Save from the inbox (single or bulk), with an optional client-facing note.
- **Add an article by link** (fetched through the safe HTTP client), so items found elsewhere can reach a client digest.
- **Client note vs internal comments:** the client note may go into digests; comments are team discussion and are never emailed.
- Collection page: items with notes and comments, manual order, remove, move; share dialog where the owner adds users as viewer or editor.
- Permissions (decided 2026-12-06): viewer reads; editor adds and removes articles, notes and comments by hand; only the owner manages shares, auto-save rules and digests.
- Auto-save rule: wordlists + optional source scope + title or body option → a collection the workspace owns, evaluated over that workspace's matched articles at ingest. "Apply to the last 7 days" button. Each saved item records the rule and terms that saved it.
- Ownership transfer (design call): the previous owner's rules and digests on that collection are disabled, not handed over, so client recipient lists never change hands; both users are notified.
- Deleting something in use (a wordlist attached to sources or rules, a collection used by digests) first shows where it is used; dependents are detached or disabled, never left broken.
- Undo after dismiss and after removing an article from a collection.

### 3.10 Email digests

- A digest = one or more collections its workspace owns (checked when saving and again before each send) + contacts from the workspace address book + schedule (manual, daily, weekly, monthly; time and time zone per digest) + mode.
- Content window: items **added to those collections since the last sent run** (cursor), so nothing is missed or repeated.
- **Review first** (default): at the scheduled time a draft run is frozen and the owner is notified (email and in-app badge), with a reminder after 48 hours. The owner previews, unticks or reorders items, edits the intro, then approves or skips the period. A later scheduled run merges into a pending draft instead of creating a second one.
- **Automatic:** the run is approved and queued at once.
- Always available: preview, "send a test to me", "send now", delivery history per recipient.
- Sending (outbox): one `OutboundEmail` per recipient, `pending → sending → sent | failed`, 3 retries with backoff, instance send-rate limit. A row stuck in `sending` for 15 minutes becomes `needs_review` and is never re-sent automatically, so a client never gets duplicates.
- Message: workspace branding (logo, accent color, footer); items grouped by collection; title, link, source, date, client note; HTML and plain-text versions; unsubscribe link plus `List-Unsubscribe` header.
- Upstream summaries: off by default, truncated when enabled, sanitized with `nh3` (never raw upstream HTML). Publishers' terms may restrict redistribution to third parties; not legal advice.
- Placeholders in subject and intro: `{contact_name}`, `{period}`, `{count}`.
- "Send now" and "Approve" are idempotent (one run per submitted form), so a double click never emails a client twice.
- Previews render in a sandboxed frame with scripts disabled.
- Logo: Portable Network Graphics (PNG) or Joint Photographic Experts Group (JPEG) images only (Scalable Vector Graphics (SVG) can carry scripts), up to 200 KB, stored in the `media` volume; emails load it from `PUBLIC_BASE_URL`.
- Sender identity: From = instance address shown as "<Workspace> via RSSPhaser"; Reply-To = the digest owner. This keeps Sender Policy Framework (SPF), DomainKeys Identified Mail (DKIM) and Domain-based Message Authentication, Reporting and Conformance (DMARC) checks aligned; the operator guide explains the records.
- Separate `MAILERS` aliases: `default` (invitations, alerts) and `digests`, so an operator can route client mail through a different provider.
- Abuse controls: quotas (recipients per digest, digests per workspace, emails per day), per-workspace and global kill switch, audit entries for every approval and send.
- Later: automatic bounce handling through provider webhooks (django-anymail, BSD-3-Clause), "view in browser" link, resending a past digest to a new contact.

### 3.11 Cross-cutting design

- **Service layer:** each app exposes `services.py`; views, admin actions, the scheduler and the future JSON API call the same functions, so the API needs no duplicated logic.
- **Domain events:** `core.Event` rows written in the same transaction as the change (`article.matched`, `article.saved`, `digest.sent`, `source.failing`). v2.0 uses them for in-app notifications and administrator alerts; webhooks, Slack and Redmine (improvement plan F1, F3, F4) plug in later without rework.
- **Feature switches** in `InstanceSettings`: collections, digests, and each adapter (only `rss` on by default).
- **Article identity:** `canonical_url` (tracking parameters removed) and `identifiers` (extracted with a fixed internal pattern, never user-supplied) are stored from v2.0, so cross-source grouping ("also reported by 3 sources") and digest de-duplication can follow without a migration.

## 4. User interface (UI)

- **Principles:**
  - Server-rendered Django templates; v1's visual identity (paper/ink/accent palette, serif headings) grown into a small component set (buttons, toggles, chips, tables, drawers, empty states).
  - In-place updates with htmx 2 (0BSD license, one vendored file, no build step), django-htmx (MIT) and Django 6.0 template partials.
  - All scripts and styles in static files, so the CSP needs no inline exceptions; htmx settings under a strict CSP: **confirm at build**.
- **Navigation:** Inbox · Sources · Wordlists · Collections · Digests · Administration (administrators). Top bar: workspace switcher (hidden with one workspace), notification badge (drafts waiting, failing sources), account menu.

| Page | Key elements |
|---|---|
| Onboarding | first-login checklist: add a source (starter packs from `config.yaml`), create a wordlist, copy your feed link |
| Inbox | unread marker, matched-term chips, source, age, score; filters (source, wordlist, date, unread, saved); search; bulk save, mark read, dismiss; keyboard shortcuts; preview drawer |
| Sources | add by type (RSS address with live preview; GitHub filter form); attach wordlists; switches; health; test against the last 7 days; Outline Processor Markup Language (OPML) import and export |
| Wordlists | include and exclude terms, mode, weight; bulk paste; test against the last 7 days; "used by" (sources, rules) |
| Collections | list with counts; detail with client notes, comments, reorder, add by link; share dialog; auto-save rules tab |
| Digests | editor (collections, contacts, schedule in words with the next send time, mode, subject, intro); live email preview; test send; draft review; delivery history |
| Contacts | workspace address book with unsubscribe status |
| Settings | profile, time zone, password, second factor, sessions, feed links, notification preferences, workspace branding |
| Administration | Django admin (users, invitations, settings, quotas, audit log) + instance health page (scheduler heartbeat, failing sources, email queue, backups) |

Sketches (illustrative final state; the KEV badge arrives with M7):

```
Inbox
+-- RSSPhaser   Inbox  Sources  Wordlists  Collections  Digests     (2) [Account v] --+
| Inbox . 23 new        [Search........] [Source v] [Wordlist v] [Last 7 days v]    |
| [ ] * Exim flaw actively exploited     BleepingComputer . 2h  [exim] [rce] (KEV)  |
|       [Save to v] [Open original] [Dismiss]                                       |
| [ ]   Patch Tuesday roundup            Krebs on Security . 5h  [patch]            |
| [Save selected to v] [Mark read]                                    < 1 2 3 >     |
+-----------------------------------------------------------------------------------+

Source detail
+-- BleepingComputer (RSS) . ok . polled 3 min ago ---------------------------------+
| Wordlists: [Linux stack x] [Ransomware x] [+ attach]  [x] Also apply general list |
| [ ] Keep every item               [Test against last 7 days]  -> 14 would match   |
+-----------------------------------------------------------------------------------+

Draft review
+-- Digest "Acme weekly" . draft 1-7 Dec . 12 items . 3 recipients -----------------+
| Intro: [This week, two actively exploited flaws affect your Linux estate...]      |
| [x] Exim flaw actively exploited   note: "Patch mail relays today"   [up][down]   |
| [ ] Vendor webinar recap           (unticked = left out)                          |
| [Preview email] [Send test to me]             [Skip this period] [Approve, send] |
+-----------------------------------------------------------------------------------+
```

- **Accessibility:** target Web Content Accessibility Guidelines (WCAG) 2.2 level AA: keyboard operable, visible focus, labelled controls, checked contrast for the v1 palette, live regions for messages; automated scan in the browser tests (tool to confirm at build).
- **Responsive** down to phone width, so inbox triage and draft approval work on a phone.
- **Small but expected:** friendly error pages (not found, server error); a maintenance page during upgrades; undo messages after dismiss and remove; the Sources page accepts a plain website address and finds its feed.
- **Email template:** table-based HTML with inline styles (no extra dependency), plain-text twin, workspace logo with alternative text.
- **Sign-off step (design proposal):** clickable static mockups of Inbox, Source, Wordlist test, Collection, Digest editor and Draft review, for the maintainer's approval at the end of M1, before screens are built.

## 5. Scalability and performance

- **Target (decided):** 10 users and 200 distinct sources; load-tested at twice that (20 users, 400 sources).
- **Reference host to validate (target, not yet measured):** 2 virtual processors, 4 GB memory, all containers on one host.
- **Budgets checked by the load test:** a full round of 400 sources finishes well inside the 15-minute default interval; the inbox page answers in under 500 ms with 5,000 items; most feed polls return `304`.
- **Built into v2.0 because they are cheap:** per-source scheduling with backoff, shared fetching, conditional requests, feed entity tags, separate thread pools, retention caps, a stateless web tier, and indexes on (workspace, matched time), (source, `dedup_id`), (collection, position) and (status, next attempt).
- **Designed, not built (recorded as Architecture Decision Records (ADRs)):**
  - parallel fetch workers that claim due sources with `select_for_update(skip_locked=True)` (supported by Django's MariaDB backend — verified);
  - single-pass multi-term matching (Aho–Corasick, e.g. `pyahocorasick`, BSD-3-Clause) if matching dominates poll time;
  - full-text search (PostgreSQL search or a MariaDB index); more web replicas;
  - a background job queue. At this scale, bounded operations run directly with hard caps (previews scan at most the newest 5,000 excerpts; add-by-link times out after 10 seconds) and email goes through the outbox. Job code is written as service functions, so it can move to Django's Tasks framework later; `django-tasks-db` (an ORM-based backend, BSD-3-Clause, still pre-1.0) is the candidate.
  - Trigger for each: a measured need, not a forecast.

## 6. Security and privacy

- Everything in section 3.7 and the SSRF-safe client of section 3.6, plus:
- **Hostile feed content:** only `http`/`https` article links are rendered, in pages and emails (blocks `javascript:` links); external links carry `rel="noopener noreferrer"`; upstream HTML is sanitized at ingest with `nh3`; templates auto-escape.
- **Imports:** OPML parsed with `defusedxml` (Python Software Foundation license; last release 2021, so confirm it is still the right choice at build).
- **Threat model** written before M3. Assets: contact lists, feed tokens, administrator accounts. Threats: SSRF, spam relay through digests, IDOR, cross-site scripting through feed content, token leakage.
- **Privacy:**
  - a data map in the documentation (accounts, contacts, Internet Protocol (IP) addresses in the audit log);
  - deleting a contact removes it everywhere; per-user export (JSON, OPML);
  - no tracking pixels or link rewriting in emails; no telemetry or phone-home;
  - audit log kept 365 days (configurable).
  - Not legal advice.

## 7. Operations and observability

- **Logs:** structured JSON with a request identifier; the scheduler logs per job and per source.
- **Health:** `/healthz` (liveness; same path as v1; no internal details) and `/readyz` (database reachable, migrations applied). The scheduler heartbeat appears on the instance health page.
- **Alerts** by email to administrators:
  - no completed polling round within twice the interval;
  - a source failing 5 times in a row;
  - emails failing or in `needs_review`;
  - a failed backup.
- **Metrics:** optional `/metrics` in Prometheus format (`prometheus-client`, Apache-2.0 and BSD-2-Clause), off by default and token-protected.
- **Backups:** optional `backup` service (nightly, 14 kept), restore guide, restore rehearsed before switch-over. Default recovery point: 24 hours (documented).
- **Upgrades:** `migrate` service, additive migrations, release notes with migration notes, `makemigrations --check` in CI.
- **Operator guide:** reverse proxy examples with Transport Layer Security (TLS), ports bound to localhost, `CSRF_TRUSTED_ORIGINS`, email Domain Name System (DNS) records, backup and restore. No paid service required; any SMTP provider works.

## 8. Production migration (v1 → v2)

- Hosting (decided 2026-12-06): the trial runs on a **separate staging host**; production receives v2 only at switch-over.
- Production layout after switch-over (design call): v2 as its own compose project with its own MariaDB container and volume. The v1 stack stays stopped but intact on the host for a 30-day rollback window, then is archived.
- v2 never writes to the v1 database: every import reads a dump file of v1 (`mariadb-dump`), never the live database.
- `manage.py import_v1 --dump <file> [--dry-run]`, safe to re-run (the dump is first restored into a temporary database):
  - administrator from `ADMIN_USER` + `ADMIN_PASSWORD_HASH`, stored as `bcrypt$…` with `BCryptPasswordHasher` added to `PASSWORD_HASHERS` (not in Django's default list — verified); a test proves login with the old password; fallback if the hash is rejected: a one-time set-password link;
  - a personal workspace for the administrator; `sources` → `Source` + `Subscription`; `keywords` → the workspace's general list; `matches` → `Article` + `InboxItem` with the same `dedup_id` and dates (v1's time-zone-less times converted to Coordinated Universal Time (UTC)); matches of deleted sources attach to a disabled placeholder source;
  - `app_state` → `InstanceSettings` (poll interval, retention).
- Old v1 paths redirect to their v2 pages (`/login`, `/logout`, `/sources`, `/keywords`); `/healthz` and `/feed.xml` keep working.
- The same import path is documented for any other v1 self-hoster.
- The staging host holds production data: same access controls as production; dumps travel encrypted (for example over Secure Shell (SSH)) and are deleted after the trial; staging sends no email (test inbox only) and is not reachable by Slack.
- **Go/no-go checklist** before switch-over: zero unexplained match differences; administrator login with the v1 password; legacy feed identifiers identical; a backup restored successfully; alerts fired in a test; rollback rehearsed.
- After switch-over: 7-day close watch on alerts and Slack; then move Slack to a token feed link and switch the public legacy `/feed.xml` off.
- Sequence:
  1. Back up the v1 production database (this dump also feeds the first staging import).
  2. Staging host: v2 stack + import → trial run for 1–2 weeks, polling the same sources independently; daily comparison of matched item identifiers against v1 production; zero unexplained differences (gaps caused by the two pollers running at different moments are reported separately).
  3. Load test on staging (section 5); rehearse the switch-over, the rollback and a backup restore.
  4. Production: stop the v1 scheduler → final dump → import → start v2 → switch the reverse proxy → watch Slack for duplicates.
  5. Rollback: stop v2, point the proxy back to v1, restart v1. Anything created in v2 after switch-over (users, collections) is lost on rollback; the runbook says so.

## 9. Open-source deliverables

- **LICENSE:** MIT for RSSPhaser's own code (maintainer decision).
  - Dependencies keep their own licenses (read from PyPI and the npm registry): Django BSD-3-Clause; mysqlclient GPL-2.0-or-later; psycopg LGPL-3.0-only; htmx 0BSD; django-allauth, django-htmx, APScheduler, gunicorn, WhiteNoise, nh3 MIT.
  - The published container image ships a third-party notices file. Revisit the database driver only if a fully permissive dependency set becomes a requirement. Not legal advice.
- **Repository:**
  - tag current `main` as `v1.0.0`; branch `release/v1` receives security fixes for 6 months after v2.0.0;
  - v2 built on a dedicated development branch and merged into `main` at v2.0.0; `v2.0.0-beta` tags let the community test first;
  - semantic versioning and a CHANGELOG.
- **Community files:** CONTRIBUTING (setup, tests, writing an adapter), CODE_OF_CONDUCT, SECURITY (private vulnerability reporting), issue and pull-request templates, "good first issue" labels, GitHub Discussions for questions, a public roadmap.
- **Definition of done for every milestone:** tests and CI green; documentation and CHANGELOG updated; security review of the change; accessibility check for interface changes.
- **Contributor experience:** development container, pre-commit hooks (ruff), `make` targets, `manage.py seed_demo` with recorded feeds (works offline), ADRs in `docs/adr/`.
- **Supply chain:** dependency lock file with hashes (pip-tools, BSD-3-Clause), Dependabot, pip-audit and a container image scan in CI, a Software Bill of Materials (SBOM) attached to each release; tools to confirm at M1.
- **CI and releases (GitHub Actions):** ruff, pytest on MariaDB and PostgreSQL, browser tests, Docker build; release workflow publishes images for amd64 and arm64 to GitHub Container Registry on version tags.
- **Documentation** in `docs/`: administrator guide, operator guide, user guide, upgrading from v1, adapter guide, architecture, configuration reference, privacy data map. Templates marked for translation from day one (English only at first). README states "no telemetry".
- **First boot:** `docker compose up` creates the first administrator from environment variables and seeds starter sources and wordlists from `config.yaml`, as v1 does.

## 10. Delivery milestones

| # | Milestone | Content | Size |
|---|---|---|---|
| M0 | v1 safety | fix the paused poll (`app/scheduler.py:46`) with a regression test; v1 backups; port and secret checks (improvement plan Phase 0); tag `v1.0.0` | S |
| M1 | Foundation | Django project, users and personal workspaces, compose, CI, design system, UI mockups signed off, ADRs, threat model draft, LICENSE and community files | M |
| M2 | Multi-user core | sources with per-source scheduling, wordlists with per-source rules and 7-day preview, engine, inbox, feed links + legacy `/feed.xml`, scheduler (lease, pools, heartbeat), retention, `rss` + `github_advisories` adapters | L |
| M3 | Administration, security, operations | invitations, allauth (second factor required for administrators, rate limits, sessions, email change), quotas, audit log, SSRF-safe client, security headers, container hardening, health, alerts, metrics, backups | M |
| M4 | Release v2.0.0 | `import_v1`, staging trial, load test, rollback and restore rehearsal, go/no-go checklist, documentation, production switch-over, 7-day close watch | M |
| M5 | v2.1.0 Collections | collections, sharing, client notes and comments, add by link, auto-save rules | M |
| M6 | v2.2.0 Digests | contacts, digests, schedules, review or automatic mode, branding, outbox, unsubscribe, delivery history | L |
| M7 | v2.3.0 More signal | `cisa_kev`, `nvd`, "actively exploited" and severity badges feeding the priority score, cross-source grouping, collection feeds | M |
| Later | Roadmap | team workspaces switched on; JSON API, then a Model Context Protocol (MCP) server; webhooks and Slack through domain events; keyword analytics; self-service data export; sign-up switch; dark mode; installable mobile web app; optional Artificial Intelligence (AI) draft of a digest intro, always approved by a person | — |

- Sizes are rough, not commitments: S = days, M = 1–2 weeks, L = 2–4 weeks of focused work.
- M5–M7 are independent of each other and can be re-ordered.
- Kept in the improvement plan backlog for re-planning on v2: Redmine plugin, inventory-driven keywords.

## 11. Critical files

- **v1, to reuse or port:** `app/matching.py` (port as is), `app/poller.py` (fetch, dedup, body extraction, retention), `app/feed.py` (feed builder), `app/templates/base.html` (visual style, toggle script), `app/config.py` (validation and seed parsing), `config.yaml` (seeds), `app/scheduler.py` (M0 fix).
- **v2, new:** `rssphaser/settings.py`; `accounts/` (users, workspaces); `sources/adapters/{base,rss,github_advisories}.py`, `sources/http.py`, `sources/scheduling.py`; `filtering/engine.py`; `articles/`; `feeds/`; `library/`; `digests/{scheduling,dispatch,mail}.py`; `core/` (events, lease, settings, `management/commands/{run_scheduler,import_v1,seed_demo}.py`); `templates/`, `static/{css,js}/`; `docker-compose.yml`, `Dockerfile`; `.github/workflows/{ci,release}.yml`; `docs/` and `docs/adr/`.
- **Design record:** on approval, this plan is committed as `docs/V2_DESIGN.md` next to `docs/IMPROVEMENT_PLAN.md`; a step-by-step implementation plan per milestone follows.

## 12. Verification

- **Engine:** table-driven tests carried over from v1 behavior (`ai` against "email", multi-word terms, `CVE-` with `contains`), plus the general-list switch, attached lists, self-contained exclude terms, "keep every item", weights and the empty-list warning.
- **Parity:** the same feed entry gives the same `dedup_id` in v1 and v2; the imported administrator logs in with the v1 password; after import, v2 `/feed.xml` returns the same item identifiers as v1.
- **Authorization:** every view tested for cross-workspace access ("not found") and for each collection role; editors and viewers cannot create auto-save rules or digests; a digest whose collection changed owner stops sending.
- **Adapters and fetching:** recorded responses only (no network in CI); the SSRF guard rejects 127.0.0.1, 10.0.0.0/8, 169.254.169.254, ::1 and redirects to them; backoff and the flood guard behave as specified.
- **Scheduler:** a second scheduler stays idle while the lease is held and takes over after it expires; a slow fetch does not delay the mail thread pool.
- **Content safety:** `javascript:` links are never rendered; upstream HTML is sanitized; feed tokens never appear in access logs.
- **Digests:** schedule math across daylight-saving changes and month ends (frozen clock); review mode never sends before approval; after a simulated crash, `sending` rows become `needs_review`; unsubscribe stops future sends; quotas and the send-rate limit hold; internal comments never appear in an email.
- **Auto-save:** a rule saves an article once, respects its source scope and requires ownership of the target collection.
- **Matcher robustness:** property-based tests (random inputs never crash; cost grows linearly with text length; tool to confirm); accented and non-Latin text cases.
- **Hardening checks:** SVG and oversized uploads rejected; HSTS, `noindex` and frame-denial headers present; a double-submitted "send now" sends once; a wordlist in use cannot be deleted silently.
- **Browser tests** (Playwright, Apache-2.0): sign-in with second factor, add a source, test a wordlist, save, add by link, review and approve a draft; accessibility scan on each key page.
- **End to end** (compose + test inbox): first boot → invite → user adds a source and a wordlist → poll → inbox and feed → save → digest preview → test send.
- **Load test** at twice the target against the budgets in section 5.
- **Production:** trial comparison report signed off before switch-over; switch-over, rollback and backup restore rehearsed on the staging host.

## 13. Decisions and inputs

- Open decisions: none. All 2026-12-06 answers and the independent reviewer's findings are reflected above; items marked "design call" or "design proposal" remain open to the maintainer's correction.
- Inputs needed from the maintainer:
  - sign-off of the UI mockups at the end of M1;
  - a staging host with Docker and outbound internet access, before M4;
  - an SMTP account and the sending domain's SPF, DKIM and DMARC records, before M6;
  - optionally, a GitHub token for the advisories adapter (M2);
  - current production volumes (sources, keywords, feed readers), to set retention defaults.

## 14. Not verified when this design was written

- GitHub advisory endpoint parameters and rate limits; CISA KEV feed address; NVD limits from the official site (seen only through `nvdlib`'s documentation).
- Django 6.2 release date and support end dates.
- htmx behavior under a strict CSP; the accessibility scanning tool; the local test-inbox tool; whether `defusedxml` is still the best OPML parser choice.
- allauth setting names for confirmed email changes; how `django-tasks-db` runs its worker (only needed if the job queue is ever built).
- Reference-host performance budgets (targets until the load test measures them).
- Whether production polling is currently paused (improvement plan item 0.1).

## 15. Full v2 build (maintainer instruction, 2026-12-06)

- **Scope:** milestones M1 to M7 (v2.0 to v2.3). The "Later" roadmap stays out. Steps that need the maintainer's infrastructure or rights are prepared, not executed: staging trial, production switch-over, SMTP account and DNS records, merging into `main`, tags, repository settings.
- **Method:** each milestone gets a step-by-step plan in `docs/plans/`. Each task is implemented test-first and independently reviewed before the next starts, and each milestone ends with a whole-milestone review. Work is pushed after every task.
- **Rulings forced by building now:**
  1. v2 builds on top of the M0 commits without waiting for them to reach `main`. M0 alone can still go to `main` from commit `d4bdf33`.
  2. v1 and v2 stay side by side through v2.0.0: v2 uses `compose.v2.yml` and `Dockerfile.v2`, and v1's root files stay untouched. Promoting v2 to the root names (and removing v1) happens only after the production switch-over, as its own small change, so **merging the v2 branch never changes what production runs**.
  3. The mockups are published for review at the end of M1; the build continues meanwhile, and requested changes are applied afterwards.
  4. Image Python 3.15 (uv 0.13.13's catalog lists final releases 3.15.0 to 3.15.2); CI tests 3.12 and 3.15.
  5. Adapter field names come from client libraries on PyPI (official documentation was unreachable while building); a manually triggered CI workflow checks the live endpoints.
  6. Local tests run against real MariaDB and PostgreSQL servers; the image build and compose smoke test run in CI.
- **Done when:** every M1 to M7 task is complete with green CI (lint; tests on MariaDB and PostgreSQL; browser; audit; compose smoke), documentation and CHANGELOG are current, and the branch is pushed. The result is a release candidate for the maintainer's staging trial and go/no-go checklist (section 8).
