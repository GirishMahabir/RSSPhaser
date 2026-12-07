# M3 — Administration, Security and Operations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make v2 operable and safe for an invite-only instance: invitations, a second factor (required for administrators), session and email management, rate limits and quotas, an audit log, structured logs, an instance health page, email alerts, optional metrics, backups, a hardened container, and the operator and administrator guides.

**Architecture:** Instance-wide concerns live in `rssphaser.core` (logging, audit, throttles, quotas, health, alerts, metrics); account concerns in `rssphaser.accounts` (invitations, profile, export, second-factor enforcement). One health report (`core/health.py`) feeds the health page, the alerts and the metrics, so the three never disagree. allauth 65.23.1 provides sign-in, password reset, email change, TOTP with recovery codes (`allauth.mfa`) and the session list (`allauth.usersessions`).

**Tech Stack:** M2 stack plus `qrcode==8.2` (allauth's TOTP QR code; only TOTP and recovery codes are enabled, so `fido2` is not needed) and `prometheus-client==0.26.0` (Apache-2.0 and BSD-2-Clause). No other new dependency: the JSON log formatter is a small stdlib class.

**Spec:** `docs/V2_DESIGN.md` §3.7 (accounts, roles, administration), §6 (security and privacy), §7 (operations and observability), §10 (M3 row), §16. Threat model: `docs/security/threat-model.md`. Carried items: M1 minors 6, 10, 12 (emailed links from `PUBLIC_BASE_URL`; admin variables visible to `web`; CI secrets), allauth's `email_change.html`/`phone_change.html` inline styles, M1's `username_key` overflow, M2 recommendation "decide where event consumers start before writing alerts".

## Global Constraints

- Everything in the M1 and M2 Global Constraints still binds: environment-only settings and `<NAME>_FILE` secrets; ORM only; strict CSP (no inline script or style; `img-src` already allows `data:`); translated strings; 404 for non-members; normalized keys in `ExactCharField` and length-checked; tests on SQLite, MariaDB and PostgreSQL via `/tmp/claude-0/s/423768564341/scratchpad/run-v2-tests.sh`; tests never depend on database text ordering; no outside network in tests; v1 files never modified.
- **Readability standard (maintainer, binding):** short functions with one job and plain names; no dense one-liners; no duplicated logic — one helper in one place; thin views calling services; comments say why. Reviewers treat violations as Important.
- Session length 12 hours (`SESSION_COOKIE_AGE = 43200`, unchanged). Invitation and password-reset links valid 3 days (`PASSWORD_RESET_TIMEOUT = 259200`).
- Second factor: TOTP plus 10 recovery codes; issuer "RSSPhaser"; mandatory for every user with `is_staff`; `InstanceSettings.require_second_factor` (default False) extends it to everyone.
- Every link sent by email (invitation, password reset, email confirmation, alerts) is built from `PUBLIC_BASE_URL`, never from the request's Host header.
- Audit log kept 365 days (`InstanceSettings.retention_audit_days`, default 365). Events (`core.Event`) are pruned after 30 days whether processed or not (no consumer exists in v2.0; ruling recorded in the M3 ledger).
- Client IP for audit and throttles: `REMOTE_ADDR`, or the right-most `X-Forwarded-For` entry when `TRUST_PROXY_HEADERS` is on (the proxy appends the real client address; anything left of it is client-supplied).
- Alerts go to active superusers with an email address, through the `default` mailer; without email configured they are logged at WARNING only.
- `/metrics` exists only when `METRICS_TOKEN` (or `METRICS_TOKEN_FILE`) is set; requests need `Authorization: Bearer <token>`; anything else gets the same 404 as a missing page.
- Container: read-only root filesystem, `/tmp` as tmpfs, `no-new-privileges`, all capabilities dropped, memory limits; `web` keeps publishing on `${WEB_BIND:-127.0.0.1}`.

## Review Focus

1. An administrator without a second factor opens `/admin/` or any page → is sent to set one up; allauth's own URLs, a direct admin URL or an htmx request cannot bypass it → Task 4 `test_staff_without_totp_cannot_reach_admin_or_pages`.
2. An invitation link used twice, or after 3 days → refused with a clear message, and the account stays without a usable password → Task 3 `test_invitation_link_single_use_and_expiry`.
3. A client sends a forged `X-Forwarded-For` → audit entries and throttles use the proxy-appended address, not the forged one → Task 2 `test_client_ip_ignores_forged_forwarded_entries`.
4. A source that keeps failing → one alert email, a reminder at most every 24 hours, one "resolved" email — never one per scheduler run → Task 11 `test_alert_sent_once_reminded_daily_and_resolved`.
5. `/metrics` without a token, with a wrong token, or with the feature off → the same 404 page → Task 12 `test_metrics_hidden_without_valid_token`.

---

### Task 1: Structured logs and request identifiers

**Files:** Create `rssphaser/core/logging.py`, `rssphaser/core/tests/test_logging.py`; modify `rssphaser/settings.py` (`LOGGING`, `MIDDLEWARE`), `rssphaser/sources/scheduler.py` and `pipeline.py` (log calls carry `source_id`, `job`).

**Interfaces — Produces:**
- `RequestIdMiddleware` (first after `NoIndexMiddleware`): uses an incoming `X-Request-ID` when it is 1–64 characters of `[A-Za-z0-9-]`, else `uuid4().hex`; stores it in a `contextvars.ContextVar`; sets the `X-Request-ID` response header.
- `current_request_id() -> str` (`""` outside a request).
- `JsonFormatter(logging.Formatter)`: one JSON object per line with `time` (ISO 8601 UTC), `level`, `logger`, `message`, `request_id`, plus any `extra` keys from an allow-list (`source_id`, `workspace_id`, `job`, `user_id`, `status`, `duration_ms`), plus `exc` (formatted traceback) when present. `LOG_FORMAT` env: `json` (default) or `text` (developer readability).
- The feed-token redaction filter (M2) applies to the formatted message of every handler, not only `django.request`.

- [ ] **Step 1: Failing tests** — `test_request_id_header_set_and_reused` (valid incoming id echoed; invalid one like `"x" * 65` or `"a b"` replaced); `test_json_formatter_fields` (parse the line; exact keys; `extra={"source_id": 3}` kept; an extra outside the allow-list dropped); `test_log_line_carries_request_id` (log inside a view → `request_id` equals the response header); `test_feed_token_redacted_in_json_lines`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` → pass; ruff; commit `Log JSON lines with a request identifier`.

### Task 2: Audit log

**Files:** Modify `rssphaser/core/models.py`, `rssphaser/core/admin.py`, `rssphaser/core/services.py` (or create `rssphaser/core/audit.py` if `services.py` would hold two responsibilities), `rssphaser/sources/retention.py` (prune audit and events), migrations; create `rssphaser/core/net.py` (`client_ip`), `rssphaser/core/tests/test_audit.py`; connect recorders in `rssphaser/accounts/signals.py`.

**Interfaces — Produces:**
- `AuditEntry`: `created_at` (indexed), `actor` (FK user, null, `SET_NULL`), `actor_label` (`CharField(150)`, the username at the time — kept after deletion), `action` (`CharField(64)`), `target` (`CharField(255)`, blank), `workspace` (FK, null, `SET_NULL`), `ip` (`GenericIPAddressField`, null), `detail` (`JSONField`, default `dict`).
- `record(action: str, *, request=None, actor=None, target: str = "", workspace=None, detail: dict | None = None) -> AuditEntry` — actor defaults to `request.user` when authenticated; ip from `client_ip(request)`.
- `client_ip(request) -> str | None` (`core/net.py`), the rule in Global Constraints; reused by Task 6.
- Action names as constants in one place (`AuditAction` `TextChoices`): `sign_in`, `sign_in_failed`, `sign_out`, `password_changed`, `password_reset`, `email_changed`, `second_factor_added`, `second_factor_removed`, `recovery_codes_used`, `user_invited`, `user_deactivated`, `user_deleted`, `instance_settings_changed`, `feed_link_created`, `feed_link_revoked`, `data_exported`.
- Recorders: Django's `user_logged_in`, `user_logged_out`, `user_login_failed` (target = the attempted login, truncated, no password); allauth signals for password, email and MFA changes; `feeds.services.create_feed_link`/`revoke` record their actions; `InstanceSettings` admin `save_model` records `instance_settings_changed` with the changed field names.
- Admin: `AuditEntry` read-only changelist (no add, change or delete), filters by action and date, search by actor label and target.
- Retention: `prune()` also deletes `AuditEntry` older than `InstanceSettings.retention_audit_days` (new field, default 365) and every `Event` older than 30 days (ruling: no event consumer exists yet).

- [ ] **Step 1: Failing tests** — `test_sign_in_and_failure_recorded` (no password anywhere in the entry); `test_entry_survives_user_deletion` (actor null, `actor_label` kept); `test_client_ip_ignores_forged_forwarded_entries` (`X-Forwarded-For: 6.6.6.6, 203.0.113.9` with `TRUST_PROXY_HEADERS` → `203.0.113.9`; without → `REMOTE_ADDR`); `test_audit_admin_is_read_only`; `test_feed_link_create_and_revoke_recorded`; `test_prune_audit_and_events`.
- [ ] **Step 2–5:** Run → FAIL; implement; migrations; `run-v2-tests.sh`; commit `Add an audit log of security-relevant actions`.

### Task 3: Invitations and emailed links

**Files:** Create `rssphaser/accounts/invitations.py`, `rssphaser/accounts/emails.py`, templates `rssphaser/templates/account/email/invitation_*.txt` (subject, plain text, HTML), `rssphaser/templates/admin/accounts/user/invite.html`, tests `rssphaser/accounts/tests/test_invitations.py`; modify `rssphaser/accounts/adapter.py`, `rssphaser/accounts/admin.py`, `rssphaser/accounts/forms.py`, `rssphaser/settings.py`.

**Interfaces — Produces:**
- `absolute_url(path: str) -> str` (`accounts/emails.py`): `PUBLIC_BASE_URL` + path; the only place emailed links are built.
- `AccountAdapter` overrides allauth's URL builders for password reset and email confirmation to use `absolute_url` (method names to confirm in allauth 65.23.1's `DefaultAccountAdapter` at build).
- `invite_user(*, username: str, email: str, invited_by, request=None) -> Invitation` — `@dataclass(frozen=True) Invitation(user, link: str, emailed: bool)`; creates an active user with an unusable password (the post-save receiver makes the personal workspace), builds a set-password link with allauth's password-reset key (`<uid>-<token>`, valid `PASSWORD_RESET_TIMEOUT`), emails it through the `default` mailer when email is configured, records `user_invited`.
- Admin: the user changelist's "Add" goes to an invite form (username, email); after submit the page shows the link once when it was not emailed. Form validates username and email uniqueness by key and that keys fit their columns (M1 `username_key` overflow carry-over: same check in `bootstrap_admin`).
- `PASSWORD_RESET_TIMEOUT = 259200`.

- [ ] **Step 1: Failing tests** — `test_invite_creates_user_without_usable_password_and_workspace`; `test_invitation_email_uses_public_base_url` (request Host `evil.example` → link starts with `PUBLIC_BASE_URL`); `test_link_shown_once_when_email_not_configured`; `test_invitation_link_single_use_and_expiry` (set the password once → second use refused; a link older than 3 days → refused, password still unusable); `test_password_reset_email_uses_public_base_url`; `test_username_whose_key_does_not_fit_is_refused` (admin form and `bootstrap_admin`).
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Invite users by email or by a one-time link`.

### Task 4: Second factor

**Files:** Modify `requirements/base.in` (add `qrcode==8.2`) and re-lock both files; `rssphaser/settings.py` (add `allauth.mfa`; `MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]`; `MFA_TOTP_ISSUER = "RSSPhaser"`); `rssphaser/core/models.py` (`InstanceSettings.require_second_factor`, default False) and migration; create `rssphaser/accounts/second_factor.py` (middleware and the rule), template overrides under `rssphaser/templates/mfa/` only where allauth's templates break the CSP, tests `rssphaser/accounts/tests/test_second_factor.py`.

**Interfaces — Produces:**
- `needs_second_factor(user) -> bool`: authenticated and (`is_staff` or `InstanceSettings.require_second_factor`) and no TOTP authenticator.
- `RequireSecondFactorMiddleware` (after `AccountMiddleware`): when `needs_second_factor`, every request except the TOTP setup URLs, sign-out, static files and `/healthz` `/readyz` redirects to the TOTP setup page (htmx requests get `HX-Redirect`).
- Records `second_factor_added`/`second_factor_removed` audit entries (Task 2 recorder).

- [ ] **Step 1: Failing tests** — `test_staff_without_totp_cannot_reach_admin_or_pages` (`/admin/`, `/admin/accounts/user/`, the inbox, an htmx request → setup page; sign-out still works); `test_member_without_totp_allowed_by_default`; `test_instance_switch_requires_it_for_everyone`; `test_sign_in_with_totp_code` (generate the code from the stored secret with allauth's TOTP helper); `test_recovery_code_signs_in_once`; `test_totp_setup_page_has_no_inline_script_or_style`.
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock (uv command in the lock headers); `run-v2-tests.sh`; browser test of the setup page (CSP clean); commit `Require a second factor for administrators`.

### Task 5: Account settings: profile, email, password, sessions

**Files:** Modify `rssphaser/settings.py` (add `allauth.usersessions`; `USERSESSIONS_TRACK_ACTIVITY = True`; `ACCOUNT_CHANGE_EMAIL = True`; `ACCOUNT_EMAIL_NOTIFICATIONS = True`; `ACCOUNT_EMAIL_VERIFICATION = "mandatory"` for new addresses), `rssphaser/urls.py`, `rssphaser/templates/includes/nav.html` (account menu); create `rssphaser/accounts/views.py`, `rssphaser/accounts/urls.py`, templates `rssphaser/templates/accounts/{settings,profile}.html` and overrides of allauth's `account/email_change.html` and `account/phone_change.html` (the originals use `style="display: none"`), tests `rssphaser/accounts/tests/test_settings_pages.py`.

**Interfaces — Produces:**
- `/settings/` (`account_settings`): links to profile, email, password, second factor, sessions, feed links, data export.
- `/settings/profile/` (`profile`): display name and time zone (existing validator).
- Email change uses allauth's flow; the confirmation link is built by Task 3's adapter; the old address is notified.
- A password change keeps the current session and ends the others (Django behaviour; tested).

- [ ] **Step 1: Failing tests** — `test_profile_updates_display_name_and_time_zone`; `test_invalid_time_zone_rejected`; `test_email_change_needs_confirmation_from_new_address` (link uses `PUBLIC_BASE_URL`; address unchanged until confirmed); `test_password_change_ends_other_sessions`; `test_sessions_page_lists_and_ends_other_sessions`; `test_settings_pages_have_no_inline_script_or_style` (every page above, including allauth's).
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; browser test at both widths; commit `Add account settings with email change and session list`.

### Task 6: Rate limits and per-user throttles

**Files:** Create `rssphaser/core/throttle.py`, `rssphaser/templates/429.html`, tests `rssphaser/core/tests/test_throttle.py`; modify `rssphaser/settings.py` (`ACCOUNT_RATE_LIMITS`), the views of wordlist preview, source test preview, feed discovery, OPML import and data export (Task 8 uses it too).

**Interfaces — Produces:**
- `allow(scope: str, key: str, *, limit: int, window_seconds: int) -> bool` — fixed window counter in the database cache (`cache.add` then `cache.incr`), so all web workers share it.
- `@throttled(scope: str, limit: int, window_seconds: int)` view decorator keyed by user id (anonymous: `client_ip`) → the `429.html` page with `Retry-After` when over the limit.
- Limits as named constants in `throttle.py`: previews 30 per 10 minutes; discovery 20 per 10 minutes; OPML import 10 per hour; export 5 per hour.
- allauth: `ACCOUNT_RATE_LIMITS = {"login_failed": "10/m/ip,5/5m/key", "reset_password": "20/m/ip,5/m/key"}` (verify the key names against allauth 65.23.1's defaults at build and keep its other defaults).

- [ ] **Step 1: Failing tests** — `test_allow_counts_per_key_and_window` (fixed `now` via cache keys); `test_preview_throttled_after_limit` (429, `Retry-After`, another user unaffected); `test_failed_sign_ins_limited`; `test_429_page_has_no_inline_script_or_style`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Throttle expensive actions and failed sign-ins`.

### Task 7: Quotas

**Files:** Modify `rssphaser/core/models.py` (`InstanceSettings`: `quota_subscriptions_per_workspace` 200, `quota_wordlists_per_workspace` 50, `quota_terms_per_list` 500, `quota_feed_links_per_user` 20) and migration; create `rssphaser/core/quotas.py`, tests `rssphaser/core/tests/test_quotas.py`; modify the services that create these objects (`sources.services.subscribe_with_status`, OPML import, starter pack, `filtering.services` list and term creation and bulk paste, `feeds.services.create_feed_link`) and their views (form error, never a 500).

**Interfaces — Produces:**
- `QuotaExceeded(ValidationError)` with a translated message naming the limit.
- `check_room(kind: str, *, used: int, adding: int = 1) -> None` — `kind` ∈ `"subscriptions"`, `"wordlists"`, `"terms"`, `"feed_links"`; reads the limit from `InstanceSettings`; 0 means unlimited.
- Bulk operations (OPML import, bulk paste, starter pack) stop at the limit and report how many were skipped for quota.

- [ ] **Step 1: Failing tests** — `test_check_room_limits_and_zero_means_unlimited`; one test per kind through its view (form error shown, nothing created beyond the limit); `test_opml_import_stops_at_quota_and_reports_skips`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Enforce per-workspace and per-user quotas`.

### Task 8: Personal data export

**Files:** Create `rssphaser/accounts/export.py`, tests `rssphaser/accounts/tests/test_export.py`; modify `rssphaser/accounts/views.py`, `urls.py`, `rssphaser/templates/accounts/settings.html`.

**Interfaces — Produces:**
- `export_user_data(user) -> dict` — `{"format": "rssphaser-export", "version": 1, "exported_at", "account": {username, email, display_name, time_zone, date_joined}, "workspaces": [{name, slug, role, wordlists: [{name, is_general, terms: [{term, mode, kind, weight, enabled}]}], subscriptions: [{label, kind, display_url, enabled, use_general_list, keep_all_items, wordlists: [names]}], inbox_item_count}], "feed_links": [{label, workspace, created_at, last_used_at, revoked_at}]}` — never tokens, token hashes, passwords or second-factor secrets.
- `GET /settings/export/` → `application/json` download `rssphaser-export-<username>.json`, throttled (Task 6), records `data_exported`. OPML per workspace stays on the sources page.

- [ ] **Step 1: Failing tests** — `test_export_contains_own_data_only` (another user's workspace absent); `test_export_never_contains_secrets` (no token hash, no password hash, no TOTP secret anywhere in the JSON text); `test_export_download_headers_and_audit`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Let users export their own data`.

### Task 9: Hardened containers and backups

**Files:** Modify `compose.v2.yml`, `Dockerfile.v2`, `.github/workflows/ci.yml` (compose-smoke), `.env.v2.example`, `.env.v2.ci` (secrets removed); create `deploy/backup.sh`.

**Interfaces — Produces:**
- Every app service: `read_only: true`, `tmpfs: [/tmp]`, `security_opt: ["no-new-privileges:true"]`, `cap_drop: [ALL]`, `mem_limit` (web 512m, scheduler 512m, migrate 256m), `pids_limit: 256`; gunicorn `--worker-tmp-dir /dev/shm`. The database keeps its default capabilities (it needs them) but gets `mem_limit: 1g` and `no-new-privileges`.
- `web` and `scheduler` blank the bootstrap variables (`ADMIN_USER`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_PASSWORD_FILE`, `ADMIN_PASSWORD_HASH`, `ADMIN_PASSWORD_HASH_FILE` set to empty in `environment:`); only `migrate` sees them.
- `backup` service under the compose profile `backup`: `mariadb:11.4` image, runs `deploy/backup.sh` (mounted read-only): daily at 02:15 UTC (sleep loop) or once with argument `once`; `mariadb-dump --single-transaction --routines` with the password from `MYSQL_PWD`, gzip to `/backups/rssphaser-<UTC timestamp>.sql.gz`, keep the newest 14, write `/backups/last-success` or `/backups/last-failure` (ISO time and a one-line reason). Readable shell (`set -eu`, small functions, comments saying why).
- `web` and `scheduler` mount the backups volume read-only at `/backups`; setting `BACKUP_STATUS_DIR` (empty = not configured) for Task 10.
- Base images pinned by digest if the registry is reachable from the build environment; otherwise keep tags, note it in the report, and rely on Dependabot (docker ecosystem).
- CI compose-smoke: generates `SECRET_KEY`, `DB_PASSWORD` and `ADMIN_PASSWORD` at run time instead of the committed values; runs `--profile backup run --rm backup once` and checks a dump and `last-success` exist; checks `web` still answers `/healthz` with the read-only filesystem.

- [ ] **Step 1:** Write `deploy/backup.sh`; check it with `sh -n` and, if available, `shellcheck`.
- [ ] **Step 2:** Edit compose, Dockerfile, env files, CI; `python3 -c "import yaml; yaml.safe_load(open('compose.v2.yml'))"` and the same for `ci.yml`.
- [ ] **Step 3:** Push and confirm the compose-smoke job passes (the controller reads the CI result; no Docker daemon locally).
- [ ] **Step 4:** Commit `Harden the containers and add a backup service`.

### Task 10: Instance health page and administration

**Files:** Create `rssphaser/core/health.py`, `rssphaser/templates/admin/health.html`, tests `rssphaser/core/tests/test_health.py`; modify `rssphaser/core/admin.py` (health view on the admin site; `InstanceSettings` admin fieldsets: polling, retention, quotas, security, features; "send a test email" action), `rssphaser/accounts/admin.py` (actions "deactivate" and "reactivate" with audit entries).

**Interfaces — Produces:**
- `@dataclass(frozen=True) HealthReport(checked_at, heartbeat_at, heartbeat_age_seconds: int | None, scheduler_stale: bool, lease_holder: str, last_poll_at, sources_total: int, failing_sources: tuple[FailingSource, ...], backup: BackupStatus, email_configured: bool)`; `FailingSource(id, kind, masked_url, failures, last_error)`; `BackupStatus(configured: bool, last_success_at, last_failure_at, failure_reason: str)`.
- `instance_health(now=None) -> HealthReport` — stale when the heartbeat is older than 180 s; failing = `consecutive_failures >= 5`; backup status read from `BACKUP_STATUS_DIR`; masked URLs through the existing masking helper (moved to a shared module if it still lives in `sources/admin.py`).
- `/admin/health/` (staff only; the second factor applies): renders the report; `/readyz` unchanged.

- [ ] **Step 1: Failing tests** — `test_report_flags_stale_scheduler_and_failing_sources` (fixed `now`); `test_backup_status_read_from_directory` (temp dir with `last-success`; missing dir → not configured); `test_health_page_staff_only` (member → redirect or 404 per admin behaviour); `test_test_email_action_sends_to_admin` (locmem backend); `test_deactivate_action_records_audit_and_disables_feed_links`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Add the instance health page and admin actions`.

### Task 11: Alerts

**Files:** Create `rssphaser/core/alerts.py`, templates `rssphaser/templates/core/email/alert_*.txt`, tests `rssphaser/core/tests/test_alerts.py`; modify `rssphaser/core/models.py` (`AlertState`) and migration; `rssphaser/sources/management/commands/run_scheduler.py` (job `alerts` every 5 minutes, lease holder only, wrapped with `with_fresh_connections`).

**Interfaces — Produces:**
- `AlertState`: `key` (`CharField(128)`, unique), `raised_at`, `last_sent_at`, `resolved_at` (null).
- `@dataclass(frozen=True) Alert(key: str, subject: str, body: str)`.
- `current_alerts(report: HealthReport, now) -> list[Alert]` — `polling_stalled` (scheduler stale, or no source polled within twice `poll_interval_minutes` while enabled subscriptions exist); `source_failing:<id>` (each failing source); `backup_failed` (configured and last failure newer than last success, or last success older than 48 hours).
- `process_alerts(now=None) -> int` — sends new alerts, reminders after 24 hours, one "resolved" email when an alert disappears; returns emails sent. No email configured → logs at WARNING and still updates `AlertState`.
- Ruling for the M2 recommendation: alerts read the health report (state), not `Event` rows; events stay a record for later consumers and are pruned after 30 days (Task 2).

- [ ] **Step 1: Failing tests** — `test_alert_sent_once_reminded_daily_and_resolved` (fixed clock across runs: first run 1 email, second run 5 minutes later 0, after 24 h 1 reminder, after clearing 1 "resolved"); `test_polling_stalled_detected`; `test_backup_failure_alert`; `test_no_email_configured_logs_warning`; `test_alerts_job_runs_only_on_lease_holder`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Email administrators about stalled polling, failing sources and backups`.

### Task 12: Metrics

**Files:** Modify `requirements/base.in` (add `prometheus-client==0.26.0`) and re-lock; `rssphaser/settings.py` (`METRICS_TOKEN = env.secret("METRICS_TOKEN", "")`); create `rssphaser/core/metrics.py`, tests `rssphaser/core/tests/test_metrics.py`; modify `rssphaser/core/urls.py`.

**Interfaces — Produces:**
- `/metrics` → Prometheus text format from a fresh `CollectorRegistry` per request with one custom collector built on `instance_health()` and a few counts: `rssphaser_sources_total`, `rssphaser_sources_failing`, `rssphaser_scheduler_heartbeat_age_seconds`, `rssphaser_last_poll_age_seconds`, `rssphaser_backup_last_success_age_seconds`, `rssphaser_inbox_items_total`, `rssphaser_users_active_total`. No per-process counters (several gunicorn workers would disagree).
- Token check with `secrets.compare_digest`; same 404 as an unknown page when the token is unset, missing or wrong; `require_safe`; excluded from audit and from the feed-token redaction concerns.

- [ ] **Step 1: Failing tests** — `test_metrics_hidden_without_valid_token` (unset, missing header, wrong token → identical 404 body); `test_metrics_values_match_health_report`; `test_metrics_content_type`.
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock; `run-v2-tests.sh`; commit `Offer optional Prometheus metrics behind a token`.

### Task 13: Operator and administrator guides

**Files:** Create `docs/OPERATIONS_V2.md`, `docs/ADMIN_GUIDE.md`, `docs/security/privacy-data-map.md`, `CHANGELOG.md`, `deploy/nginx.example.conf`, `deploy/maintenance.html`; modify `docs/security/threat-model.md`, `README.md` (v2 section links), `.env.v2.example` (every M3 variable documented).

**Content (each a short section, plain language):**
- Operator guide: requirements; first start; reverse proxy with TLS (nginx example forwarding `Host` and `X-Forwarded-Proto`, appending `X-Forwarded-For`, `client_max_body_size 2m`, serving `maintenance.html` while `web` is down); `PUBLIC_BASE_URL`, `CSRF_TRUSTED_ORIGINS` behaviour, `WEB_BIND`/`WEB_PORT`; email (any SMTP provider; SPF, DKIM, DMARC records explained); backups and restore (the `backup` profile, rehearsing a restore into a separate project as in the v1 guide); upgrades (pull, build, `migrate` runs first; release notes); health, alerts and metrics; second factor for administrators; limits (no outbound HTTP proxy in v2.0; feed addresses with credentials unsupported; DNS lookups outside the 60-second fetch deadline; host-specific NAT64 prefixes not detected); removing the bootstrap variables after first start.
- Administrator guide: inviting users, roles, deactivating, quotas, instance settings, audit log, health page, what administrators cannot see (workspace content) and why.
- Privacy data map: each stored category (accounts, workspaces, wordlists, subscriptions, articles, inbox marks, feed links, audit log with IP addresses, sessions), where it lives, retention, who can see it, how it is exported or deleted. Not legal advice.
- Threat model: M3 rows marked done with their tests; remaining risks.
- CHANGELOG: "Unreleased — v2.0.0" with M1, M2, M3 highlights in user terms.

- [ ] **Step 1:** Write the documents; every command in them either run here (and say so) or marked "not run here".
- [ ] **Step 2:** Check internal links resolve (small script over the Markdown files) and `nginx -t` on the example if nginx is installable; otherwise mark it untested.
- [ ] **Step 3:** Commit `Add the operator and administrator guides`.

---

## End of M3

- All CI jobs green, including compose-smoke with the hardened containers and a backup run; the branch pushed; whole-milestone review done (readability and duplication sweep included).
- Not verified here: base image digests if the registry is unreachable; nginx example if nginx cannot be installed; SPF/DKIM/DMARC with a real provider (the maintainer's SMTP account, before M6).
