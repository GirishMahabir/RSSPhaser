# M4 — v2.0.0 Release Candidate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make v2 ready for the maintainer's staging trial and production switch-over: import a v1 database dump, keep old v1 paths working, compare v1 and v2 matches during the trial, measure the performance budgets, publish release images, and document the upgrade, the go/no-go checklist, the switch-over and the rollback.

**Architecture:** A small `rssphaser.legacy_v1` app reads a v1 database (restored from a dump into a temporary database) through unmanaged models on a separate database alias `v1`; it turns rows into plain dataclasses (`V1Snapshot`). An import service maps the snapshot into v2 through the existing services and the pipeline's article-building helpers, idempotently. Load-test tooling lives in its own removable app, `rssphaser.loadtest`. Nothing in this milestone touches production: the staging trial, the switch-over, tags and the merge stay with the maintainer.

**Tech Stack:** M3 stack. No new runtime dependency. Release workflow uses Docker Buildx's built-in SBOM attestation and one image scanner action pinned by commit SHA.

**Spec:** `docs/V2_DESIGN.md` §5 (budgets), §8 (production migration), §9 (release, notices, docs), §10 (M4 row), §12 (parity, load test, production), §15 (rulings: v1 and v2 side by side; nothing here changes what production runs). Carried from M3 (ledger rulings): guard against an administrator deactivating themself in `UserAdmin.save_model`; alert texts built from the threshold constants; `ADMINS` must stay unset (redaction).

## Global Constraints

- Everything in the M1–M3 Global Constraints still binds: environment-only settings and `<NAME>_FILE` secrets; ORM only (unmanaged models for v1 tables, no raw SQL); strict CSP; translated strings; 404 for non-members; tests on SQLite, MariaDB and PostgreSQL via `/tmp/claude-0/s/423768564341/scratchpad/run-v2-tests.sh`; tests never depend on database text ordering; no outside network in tests; v1 files (`app/`, root `Dockerfile`, root compose, `requirements*.txt`, `config.yaml`) never modified.
- **Readability standard (maintainer, binding):** short functions with one job and plain names; no dense one-liners; no duplicated logic — one helper in one place (import reuses the pipeline's article helpers and the source services; it never copies them); thin views and commands calling services; comments say why. Reviewers treat violations as Important.
- v2 never connects to the live v1 database: v1 data is read only from a dump restored into a temporary database named `rssphaser_v1_import` (override with `V1_DB_NAME`).
- v1 times are naive UTC (`app/models.py` `_utcnow` stored without zone): read them as UTC, never as server-local time.
- Imported items keep v1's `dedup_id` exactly; the legacy `/feed.xml` then serves the same item identifiers as v1 (`app/feed.py:42-43`: `fe.id` and `fe.guid` are the `dedup_id`).
- The import never fetches from the network and never consumes quotas (an administrator's one-off operation; ruling recorded here).
- Budgets (§5): one polling round of 400 sources finishes well inside 15 minutes; the inbox page renders in under 500 ms with 5,000 items; most feed polls answer `304`.
- Every command in documentation is either run here (say so) or marked "not run here"; Docker is not available locally.
- Seeding load-test data refuses to run when the database holds any user who is not a load-test user.

## Review Focus

1. The import is run twice on the same dump → the second run creates nothing and reports zero new rows → Task 3 `test_import_twice_creates_nothing_new`.
2. A v1 match whose source was deleted in v1 → kept, attached to one disabled placeholder subscription per missing source, never polled → Task 3 `test_matches_of_deleted_sources_kept_on_disabled_placeholder`.
3. v1 timestamps without a zone → stored as the same instant in UTC; the legacy feed's dates equal v1's → Task 3 `test_naive_v1_times_are_utc`.
4. The owner already subscribes to a feed that the dump also contains → the existing subscription is reused, no duplicate source or subscription → Task 3 `test_existing_subscription_reused`.
5. `--dry-run`, or a failure half-way → no v2 row changes, and the wrapper script drops the temporary database either way → Task 4 `test_dry_run_and_failure_leave_no_rows` and the script's `trap`.

---

### Task 1: Carried M3 fixes

**Files:** Modify `rssphaser/accounts/admin.py` (`UserAdmin.save_model`), `rssphaser/core/alerts.py` and its templates; tests in `rssphaser/accounts/tests/test_admin.py`, `rssphaser/core/tests/test_alerts.py`; add a one-line comment next to `LOGGING` in `rssphaser/settings.py` saying `ADMINS` must stay unset because Django's `mail_admins` handler bypasses the redaction.

**Interfaces — Produces:** none new. Alert subjects and bodies take "48 hours" and "twice the polling interval" from the constants `health.py` defines (no literal numbers in templates or messages).

- [ ] **Step 1: Failing tests** — `test_admin_cannot_untick_own_active_box` (form saved with `is_active=False` for `request.user` → user stays active, an error message is shown, no audit entry); `test_alert_text_follows_thresholds` (monkeypatch the backup-age constant to 72 hours → the alert body says 72).
- [ ] **Step 2: Run → FAIL. Step 3: implement. Step 4: run → PASS; `run-v2-tests.sh`; ruff.**
- [ ] **Step 5: Commit** `Stop administrators deactivating themselves; build alert texts from the thresholds`.

### Task 2: Read a v1 database

**Files:** Create app `rssphaser/legacy_v1/` (`apps.py`, `models.py`, `router.py`, `reader.py`, `tests/`); modify `rssphaser/settings.py` (`INSTALLED_APPS`, `DATABASE_ROUTERS`, the `v1` alias), `rssphaser/core/env.py` if the alias needs a helper, `.env.v2.example` (`V1_DB_NAME`, `V1_DB_HOST`, `V1_DB_PORT`, `V1_DB_USER`, `V1_DB_PASSWORD`/`_FILE`, each defaulting to the v2 `DB_*` value except the name).

**Interfaces — Produces:**
- Unmanaged models (`managed = False`, exact v1 table and column names from `app/models.py`): `V1Source` (`sources`), `V1Keyword` (`keywords`), `V1Match` (`matches`), `V1AppState` (`app_state`).
- `V1Router`: these four models read from alias `"v1"` only; never written; never migrated (`allow_migrate` returns False for them on every alias and False for every other model on `"v1"`).
- The `"v1"` alias exists only when `V1_DB_NAME` is set (MariaDB engine; a v1 dump is MariaDB SQL).
- `reader.py`: frozen dataclasses `V1SourceRow(id, name, url, enabled, created_at)`, `V1KeywordRow(id, term, mode, enabled)`, `V1MatchRow(id, source_id, source_name, dedup_id, title, link, body, author, published_at, fetched_at)`, `V1Snapshot(sources, keywords, matches, settings: dict[str, str])`; `read_snapshot(using: str = "v1") -> V1Snapshot` — every datetime made aware as UTC; `None` text fields become `""`; matches ordered by `id`.

- [ ] **Step 1: Failing tests** (test settings point the `v1` alias at a second SQLite database; a fixture creates the four tables with `schema_editor` for the unmanaged models and inserts rows) — `test_snapshot_reads_every_table`; `test_naive_times_become_utc` (stored `2026-03-01 10:00:00` → `datetime(2026, 3, 1, 10, 0, tzinfo=UTC)`); `test_router_never_migrates_or_writes_v1` (`allow_migrate` False; `db_for_write` refuses: saving a `V1Source` raises).
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` (the v1 alias is SQLite on every leg); migration check (no migration for unmanaged models); commit `Read a restored v1 database into plain rows`.

### Task 3: Import service

**Files:** Create `rssphaser/legacy_v1/importer.py`, `rssphaser/legacy_v1/tests/test_importer.py`; modify `rssphaser/sources/pipeline.py` (make the article-building helpers public in a shared module, e.g. `rssphaser/articles/building.py` with `bounded_item(item)` and `article_fields(item)`, used by both the pipeline and the importer — no copy), `rssphaser/sources/services.py` (a source-creating path without the immediate refetch, e.g. `subscribe_with_status(..., fetch_now: bool = True, check_quota: bool = True)` — one path, not two), `rssphaser/core/audit.py` (`AuditAction.V1_IMPORTED`).

**Interfaces — Consumes:** `V1Snapshot` (Task 2); `ensure_general_list(workspace)`; the rss adapter's `canonical_config` and `fetch_key`; `NormalizedItem`.
**Produces:**
- `@dataclass(frozen=True) ImportReport(sources_created, sources_reused, placeholders_created, keywords_created, keywords_skipped, articles_created, articles_skipped, inbox_items_created, settings_applied: tuple[str, ...], legacy_feed_user: str)`.
- `import_snapshot(snapshot: V1Snapshot, owner, *, actor=None) -> ImportReport` — runs in one `transaction.atomic()`; target = the owner's personal workspace:
  - each v1 source → rss subscription (label = v1 name, enabled = v1 enabled), reusing an existing source and subscription by fetch key; new sources get `next_poll_at = now` and no backfill refetch;
  - each v1 keyword → general list, `kind=include`, `weight=1`, same mode and enabled; a term already in the list (by its normalized key) is skipped;
  - each v1 match → `NormalizedItem` (body as HTML) → `Article` with the v1 `dedup_id` via `article_fields`, then `InboxItem` (`matched_terms=[]`, `score=0`, `matched_at=fetched_at`); existing `(source, dedup_id)` articles and existing inbox items are skipped;
  - matches whose `source_id` has no v1 source → one placeholder per missing id: rss source with `config={"url": ""}`, `fetch_key = sha256("v1-archive:<id>")`, subscription disabled, label = the match's `source_name` or "Deleted v1 source <id>";
  - `app_state` → `InstanceSettings.poll_interval_minutes`, `retention_inbox_max_items` (from `retention_max_matches`), `retention_inbox_days` (from `retention_max_age_days`), each only when the value is a valid integer for the field's validators; names applied listed in the report;
  - `InstanceSettings.legacy_feed_user = owner`;
  - one audit entry `v1_imported` with the report counts as `detail`.

- [ ] **Step 1: Failing tests** — `test_import_maps_sources_keywords_matches_settings`; `test_import_twice_creates_nothing_new`; `test_matches_of_deleted_sources_kept_on_disabled_placeholder`; `test_naive_v1_times_are_utc` (legacy feed `pubDate` equals the v1 instant); `test_existing_subscription_reused`; `test_legacy_feed_serves_v1_dedup_ids` (GET `/feed.xml` → item `guid`s equal the snapshot's `dedup_id`s, newest first, capped as the feed already caps); `test_import_ignores_quotas_and_does_not_fetch` (quota 0 still imports; no HTTP client is constructed); `test_invalid_app_state_value_not_applied`.
- [ ] **Step 2–5:** Run → FAIL; implement; the pipeline tests still pass unchanged after the helper move; `run-v2-tests.sh`; migration check (the audit choice adds no migration if `action` has no choices); commit `Import a v1 snapshot into the administrator's workspace`.

### Task 4: `import_v1` command, wrapper script and end-to-end check

**Files:** Create `rssphaser/legacy_v1/management/commands/import_v1.py`, `deploy/import-v1.sh`, `rssphaser/legacy_v1/tests/fixtures/v1-sample.sql` (a real `mariadb-dump` of a small v1 database: build it here by creating v1's tables with v1's own SQLAlchemy models against the local MariaDB 10.11, inserting a handful of rows — two sources, one deleted source's matches, three keywords, six matches, three `app_state` keys — and dumping; say so in the report), `rssphaser/legacy_v1/tests/test_command.py`; modify `compose.v2.yml` (a throwaway `v1db` service under the `v1import` profile) and `.github/workflows/ci.yml` (compose-smoke runs `deploy/import-v1.sh` with the fixture: a dry run, a failing run and the real import, then checks the `/feed.xml` guids and that no `v1db` container or volume remains). Amended during the build: the first design used the production `db` container's root account, which the compose file's random root password does not allow.

**Interfaces — Produces:**
- `manage.py import_v1 --owner <username> [--dry-run]` — reads the `v1` alias (error with a clear message when `V1_DB_NAME` is unset or the database is missing); prints the `ImportReport` one line per count; `--dry-run` runs the import inside a transaction it rolls back and prints "dry run: nothing saved".
- `deploy/import-v1.sh <dump.sql|dump.sql.gz> <owner> [--dry-run]` — starts the throwaway `v1db` container with a root password generated for this run, loads the dump into `rssphaser_v1_import` (dropping the `CREATE DATABASE`/`USE` lines that `mariadb-dump --databases` writes), runs `import_v1` in a one-off `web` container pointed at `v1db`, and removes the container with its volume in a `trap` on every exit path; the production `db` container is never touched and no password appears on a command line.

- [ ] **Step 1: Failing tests** — `test_command_reports_counts` (v1 alias on SQLite with fixture rows); `test_dry_run_and_failure_leave_no_rows` (dry run → v2 row counts unchanged; an exception injected after sources → no rows); `test_missing_v1_alias_explains_itself`; `test_import_script_drops_database_on_every_exit` (static check: the script sets `-eu`, a `trap` that drops `rssphaser_v1_import`, and no `-p<password>`).
- [ ] **Step 2: Run → FAIL. Step 3: implement. Step 4:** run the fixture end to end locally against MariaDB 10.11 (load with the `mariadb` client, run the command with `V1_DB_NAME`, check feed guids) and record the output; `run-v2-tests.sh`; shellcheck; YAML parse of `ci.yml`.
- [ ] **Step 5: Commit** `Add the v1 import command and its wrapper script`. Push and confirm compose-smoke passes.

### Task 5: Old v1 paths

**Files:** Modify `rssphaser/urls.py` (or a small `rssphaser/legacy_v1/urls.py` included from it); create `rssphaser/legacy_v1/views.py`, tests `rssphaser/legacy_v1/tests/test_paths.py`.

**Interfaces — Produces:** permanent-safe redirects (`302`, so they can change later): `/login` → allauth login; `/logout` → allauth logout page (never a GET sign-out); `/sources` → the signed-in user's personal workspace sources page; `/keywords` → its general wordlist page; signed-out requests to `/sources` and `/keywords` → login with `next`. `/healthz` and `/feed.xml` keep their current behaviour (regression tests only).

- [ ] **Step 1: Failing tests** — `test_v1_paths_redirect` (each path, signed in and signed out; `next` preserved); `test_logout_path_does_not_sign_out_on_get`; `test_healthz_and_feed_unchanged`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Redirect the old v1 paths to their v2 pages`.

### Task 6: Staging comparison report

**Files:** Create `rssphaser/legacy_v1/compare.py`, `rssphaser/legacy_v1/management/commands/compare_v1.py`, tests `rssphaser/legacy_v1/tests/test_compare.py`.

**Interfaces — Produces:**
- `@dataclass(frozen=True) Comparison(window_start, window_end, only_in_v1: tuple[str, ...], only_in_v2: tuple[str, ...], near_edges: tuple[str, ...], matched: int)`.
- `compare(snapshot: V1Snapshot, owner, *, since: datetime, until: datetime, edge_minutes: int) -> Comparison` — compares `dedup_id`s of v1 matches fetched in the window with the owner's inbox items matched in the window; an identifier missing on one side whose time lies within `edge_minutes` of either window edge goes to `near_edges` (the two pollers ran at different moments), not to the two "only in" lists. Default `edge_minutes` = the instance poll interval.
- `manage.py compare_v1 --owner <username> --since <ISO date> [--until <ISO date>] [--json]` — prints counts and each list; exit status 0 even with differences (it reports; the go/no-go checklist judges).

- [ ] **Step 1: Failing tests** — `test_identical_sets_match`; `test_differences_listed_per_side`; `test_items_near_window_edges_reported_separately`; `test_json_output_shape`.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh`; commit `Report v1 and v2 match differences for the staging trial`.

### Task 7: Load-test tooling

**Files:** Create app `rssphaser/loadtest/` (`apps.py`, `seeding.py`, `benchmarks.py`, `management/commands/seed_load_test.py`, `benchmark_poll.py`, `benchmark_pages.py`, `tests/`); modify `rssphaser/settings.py` (`INSTALLED_APPS`).

**Interfaces — Produces:**
- `seed_load_test --users 20 --sources 400 --items-per-workspace 5000` — load-test users are named `loadtest-<n>` with unusable passwords; each gets subscriptions spread over the shared sources, a general list of 20 terms, and inbox items; refuses (non-zero exit, no writes) when any other user exists, unless the only other users are the bootstrap administrator and `--allow-admin` is given; `--remove` deletes everything it created.
- `benchmark_poll` — one polling round over every enabled source using a canned-response HTTP client (a fixed feed body per source, conditional requests answering `304` on the second round) injected into the existing pipeline; prints round duration and the 15-minute budget verdict. The network itself is not measured (said in the output).
- `benchmark_pages` — with Django's test `Client` signed in as a load-test user: inbox page with 5,000 items (median and 95th percentile over 20 requests against the 500 ms budget) and the user's feed link twice (first `200`, then `304` with the returned validator); prints a verdict per budget.
- Budgets as named constants in `benchmarks.py`, taken from §5.

- [ ] **Step 1: Failing tests** (small numbers: 2 users, 5 sources, 30 items) — `test_seed_refuses_with_real_users`; `test_seed_and_remove_round_trip`; `test_benchmark_poll_reports_budget_verdict`; `test_benchmark_pages_measures_inbox_and_feed_304`.
- [ ] **Step 2–4:** Run → FAIL; implement; run the full-size seed and both benchmarks once locally on MariaDB 10.11 and record the numbers in the report as "measured on the development container, not the reference host"; `run-v2-tests.sh`.
- [ ] **Step 5: Commit** `Add load-test seeding and benchmarks`.

### Task 8: Release workflow, notices and image scan

**Files:** Create `.github/workflows/release.yml`, `deploy/third_party_notices.py`, tests `rssphaser/core/tests/test_release_workflow.py`; modify `Dockerfile.v2` (generate `/app/THIRD_PARTY_NOTICES.txt` in the build stage from installed package metadata with `deploy/third_party_notices.py`, copy it into the final image), `.github/workflows/ci.yml` (scan the built v2 image; fail on CRITICAL findings that have a fix).

**Interfaces — Produces:**
- `release.yml`: runs only on tags matching `v2.*`; `permissions: contents: read, packages: write`; builds `Dockerfile.v2` for `linux/amd64,linux/arm64` with Buildx and pushes to `ghcr.io/<owner>/rssphaser` with the tag and `latest` only for tags without a `-` suffix; `sbom: true` and `provenance: true`; every third-party action pinned by full commit SHA with the version in a comment (look the SHAs up with `gh api`, say which in the report).
- `deploy/third_party_notices.py` — stdlib only (`importlib.metadata`): one block per installed distribution with name, version, license expression or classifier, and the license file text when the distribution ships one; sorted by lower-cased name in Python, not by a database.
- Nothing is tagged or published in this task.

- [ ] **Step 1: Failing tests** — `test_release_runs_only_on_v2_tags`; `test_release_actions_pinned_by_sha`; `test_release_builds_both_architectures_with_sbom`; `test_notices_list_every_installed_distribution` (run the script in the venv; every `importlib.metadata.distributions()` name appears).
- [ ] **Step 2–5:** Run → FAIL; implement; YAML parse; `run-v2-tests.sh`; commit `Add the release workflow, third-party notices and an image scan`; push and confirm CI (including the scan) passes.

### Task 9: Upgrade, switch-over and user documentation

**Files:** Create `docs/UPGRADING_FROM_V1.md`, `docs/USER_GUIDE.md`, `docs/ADAPTERS.md`, `docs/ARCHITECTURE.md`, `rssphaser/core/tests/test_config_reference.py`; modify `.env.v2.example`, `CHANGELOG.md` (M4 entries; "Unreleased — v2.0.0"), `README.md` (links), `docs/OPERATIONS_V2.md` (link to the upgrade guide).

**Content (short sections, plain language, bullet points, abbreviations defined at first use, every command "run here" or "not run here"):**
- Upgrading from v1: what moves and what does not (v1 match terms are not stored, so imported inbox items show no matched terms); the import (`deploy/import-v1.sh`, dry run first); the staging trial (1–2 weeks, daily `compare_v1`, how to read `near_edges`); the load test (`seed_load_test`, `benchmark_poll`, `benchmark_pages`, `--remove` afterwards; measured network time comes from the health page during the trial); the **go/no-go checklist** from §8 as checkboxes; the switch-over sequence from §8 step by step; the rollback (anything created in v2 after switch-over is lost); the 7-day watch; moving Slack to a token feed link and switching `legacy_feed_user` off; staging handling rules (encrypted transfer, dumps deleted, no email, not reachable by Slack). Promoting v2 to the root file names is a separate change after the switch-over (§15 ruling 2).
- User guide: inbox, sources, wordlists (general list, attached lists, exclude terms, weights, test against the last 7 days), feed links, settings and second factor, data export.
- Adapter guide: the adapter interface (`rssphaser/sources/adapters/base.py`), the registry and its entry point group, a minimal adapter with its test using recorded responses, the trust note (adapters run with full trust).
- Architecture: the apps and their responsibilities, the polling pipeline, the scheduler lease, the one health report, where to add or remove a feature.
- `test_config_reference.py`: every environment variable name read in `rssphaser/settings.py`, `rssphaser/core/env.py` and `compose.v2.yml` appears in `.env.v2.example` (collect names by reading the files as text with one small, readable regular expression per form).

- [ ] **Step 1:** Write `test_config_reference.py` → run → note any missing variable; add it to `.env.v2.example`.
- [ ] **Step 2:** Write the documents, each claim checked against the code.
- [ ] **Step 3:** Internal link check (script in the scratchpad), `run-v2-tests.sh`.
- [ ] **Step 4: Commit** `Add the upgrade, user, adapter and architecture guides`.

---

## End of M4

- All CI jobs green, including compose-smoke with the import end to end and the image scan; the branch pushed; whole-milestone review done (readability and duplication sweep included).
- Prepared, not executed (maintainer's infrastructure or rights): the staging trial and its comparison reports, the load test on the reference host, the switch-over, the rollback and restore rehearsals, tagging `v2.0.0-beta`/`v2.0.0`, publishing images, merging into `main`.
- Not in M4: `seed_demo` with recorded feeds and a development container (§9 contributor experience) — later, with M5–M7 or after v2.0.0.
