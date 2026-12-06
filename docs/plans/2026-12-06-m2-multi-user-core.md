# M2 — Multi-user Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each workspace subscribes to sources (RSS/Atom and GitHub Security Advisories) that are fetched once and shared, filters them with per-source wordlists, reads the results in an inbox, and pulls them through private feed links; the legacy `/feed.xml` keeps serving the imported administrator's items.

**Architecture:** New apps `rssphaser.filtering` (engine, wordlists), `rssphaser.sources` (models, safe HTTP client, adapters, pipeline, scheduling), `rssphaser.articles` (articles, recent items, inbox) and `rssphaser.feeds` (feed links and feed views), plus core models for instance settings, domain events and the scheduler lease. A single scheduler process (`manage.py run_scheduler`, APScheduler) holds a database lease, ticks every 30 seconds, and polls due sources in a thread pool. Screens use the M1 layout, htmx and Django template partials; every workspace screen lives under `/w/<slug>/` behind `workspace_role_or_404`.

**Tech Stack:** M1 stack plus APScheduler 3.11.3, feedparser 6.0.14, nh3 0.3.8, urllib3 2.8.0, certifi 2026.11.20, defusedxml 0.7.1. RSS output uses Django's built-in `django.utils.feedgenerator` instead of v1's feedgen, so no lxml build is needed on Python 3.15 (see Task 11).

**Spec:** `docs/V2_DESIGN.md` §3.2–3.8, §3.11, §4, §5, §6, §15; milestone M2 in §10. v1 reference code (read-only): `app/matching.py`, `app/poller.py`, `app/feed.py`, `config.yaml`. M1 ruling L carried in: the safe HTTP client, listed under M3 in the design, is built here as Task 4 because M2's adapters fetch addresses that members type. (Ruling K, first planned for Task 1, was done in M1's final fix wave.)

## Global Constraints

- Everything in the M1 plan's Global Constraints still binds (environment-only settings, `<NAME>_FILE` secrets, ORM only, strict CSP with no inline script/style, `{% translate %}`, 404 for non-members, normalized keys for uniqueness, tests on SQLite, MariaDB and PostgreSQL via `/tmp/claude-0/s/423768564341/scratchpad/run-v2-tests.sh`).
- Literal keyword matching only: no regular expressions built from user input. Fixed internal patterns are allowed only for identifier extraction (CVE and GHSA).
- Every normalized key column (names people type) uses `rssphaser.core.fields.ExactCharField`, so MariaDB compares it byte for byte like PostgreSQL and SQLite (M1 ruling O).
- Matching normalization: `unicodedata.normalize("NFKC", s).casefold()`, once per text and once per term. Word mode: the term must be bounded by a character for which `str.isalnum()` is false, or by the string edge, on both sides (v1 semantics).
- Wordlist rules (design §3.5): general list applied when `use_general_list` is on (default on); lists are self-contained (an exclude term cancels only its own list); `keep_all_items` (default off) bypasses filtering; no applied include terms and `keep_all_items` off means nothing matches.
- RSS dedup id is byte-identical to v1 `_entry_dedup_id`: SHA-256 hex of `id`/`guid` when present, else of `link + "\n" + title`.
- One `Source` per fetch key: `fetch_key = sha256_hex(kind + "\n" + json.dumps(canonical_config, sort_keys=True, separators=(",", ":")))`.
- Scheduler: tick every 30 s; lease name `scheduler`, time to live 90 s; heartbeat every 60 s; fetch thread pool size from env `FETCH_WORKERS` (default 5).
- Polling: instance default interval 15 min; adapter minimums `rss` 5 min, `github_advisories` 30 min; jitter up to +10 %; on failure `interval × 2^consecutive_failures`, capped at 360 min; `Retry-After` honored when longer.
- Flood guard: at most `InstanceSettings.flood_guard_per_poll` (default 200) new inbox items per source per poll.
- Retention defaults: inbox 90 days or 5,000 items per workspace; recent items 7 days; processed events 30 days.
- Safe HTTP: `http`/`https` only; every resolved address must be globally routable, re-checked on every redirect (at most 5); connect to the validated address (no second DNS lookup); 10 MB body cap; timeouts connect 10 s, read 20 s, whole request 60 s; 3 attempts on connection errors or timeouts with 1 s then 2 s back-off; User-Agent `RSSPhaser/2.0 (+https://github.com/GirishMahabir/RSSPhaser)`; environment proxy variables are ignored.
- Rendered article links are `http`/`https` only; stored HTML is sanitized with nh3 at ingest.
- Feed links: token `secrets.token_urlsafe(32)`, stored only as SHA-256 hex, shown once; feeds cap 200 items, newest first; entity tag + `304`; `Referrer-Policy: no-referrer`; tokens redacted from access logs. Legacy `/feed.xml` item `guid` = the article's `dedup_id`.

## Review Focus

1. Two workspaces subscribed to the same source with different wordlists: each receives only its own matches → Task 9 `test_two_workspaces_same_source_get_their_own_matches`.
2. A source that redirects to a private address is refused, and its health shows why → Task 4 `test_redirect_to_private_address_is_blocked` and Task 9 `test_blocked_source_records_error_and_backs_off`.
3. A wordlist term made only of punctuation or spaces is rejected (it would otherwise match far too much) → Task 3 `test_term_without_letters_or_digits_is_rejected`.
4. A feed reader holding an old entity tag receives the new content after new matches → Task 11 `test_etag_changes_after_new_match`.
5. Entries without a publication date sort after dated ones in feeds and the inbox → Task 11 `test_undated_items_sort_last` and Task 14 `test_inbox_orders_undated_last`.

---

### Task 1: Instance settings, domain events and the scheduler lease

**Files:** Modify `rssphaser/core/models.py` (exists, docstring only), `rssphaser/core/admin.py` (create if absent), `rssphaser/accounts/admin.py` (two M1 carry-overs below); create `rssphaser/core/services.py`, `rssphaser/core/migrations/0001_initial.py` (generated), `rssphaser/core/tests/test_models_core.py`.

**Interfaces — Produces:**
- `InstanceSettings` (always `pk=1`; `save()` forces it): `poll_interval_minutes` (default 15, min 1), `retention_inbox_days` (90), `retention_inbox_max_items` (5000), `recent_item_days` (7), `flood_guard_per_poll` (200), `legacy_feed_user` (FK `User`, null, `SET_NULL`), `adapter_rss_enabled` (True), `adapter_github_advisories_enabled` (False), `scheduler_heartbeat_at` (null). Classmethod `get() -> InstanceSettings` (get or create `pk=1`).
- `Event`: `kind` (`CharField(64)`), `workspace` (FK, null, `CASCADE`), `payload` (`JSONField`, default `dict`), `created_at`, `processed_at` (null); index on (`processed_at`, `created_at`).
- `SchedulerLease`: `name` (`CharField(32)`, primary key), `holder` (`CharField(128)`), `expires_at`.
- `services.record_event(kind: str, *, workspace=None, payload: dict | None = None) -> Event`.
- `services.acquire_lease(name: str, holder: str, ttl_seconds: int, now: datetime | None = None) -> bool`: one conditional `UPDATE … WHERE name=? AND (holder=? OR expires_at<=now)`; creates the row when missing (a creation race counts as not acquired). `services.release_lease(name: str, holder: str, now=None) -> None`.
- Admin: `InstanceSettings` editable, no add/delete; `Event` read-only list.
- Carried from M1 (rulings Q and R), in `rssphaser/accounts/admin.py`: replace the `WorkspaceAdmin.get_actions` override with `actions = None` (Django 6.1.4 warns that overriding `get_actions()` without `action_location` is deprecated; `actions = None` disables the bulk delete without an override), and make `WorkspaceAdmin.has_delete_permission` read `(match.url_name or "")`. The existing admin tests must pass and the test output must no longer show `RemovedInDjango2028Warning`.

- [ ] **Step 1: Failing tests** — `test_get_creates_defaults` (all defaults above), `test_save_keeps_single_row` (saving a second instance still leaves one row with pk 1), `test_first_holder_acquires`, `test_other_holder_denied_while_valid`, `test_same_holder_renews` (expiry moves forward), `test_takeover_after_expiry` (fixed `now` values), `test_release_lets_another_holder_acquire`, `test_record_event_stores_payload`.
- [ ] **Step 2:** Run `run-v2-tests.sh rssphaser/core` → FAIL.
- [ ] **Step 3:** Implement; `python manage.py makemigrations core`.
- [ ] **Step 4:** `run-v2-tests.sh` → all pass on three databases; ruff clean; migration check clean.
- [ ] **Step 5:** Commit `Add instance settings, domain events and the scheduler lease`.

### Task 2: Matching engine

**Files:** Create `rssphaser/filtering/__init__.py`, `rssphaser/filtering/apps.py` (`name = "rssphaser.filtering"`, `label = "filtering"`), `rssphaser/filtering/engine.py`, `rssphaser/filtering/tests/__init__.py`, `rssphaser/filtering/tests/test_engine.py`; modify settings (`INSTALLED_APPS`).

**Interfaces — Produces (all in `engine.py`, no database access):**
- `normalize(text: str) -> str`.
- `@dataclass(frozen=True) Term(display: str, needle: str, mode: str, weight: int = 1)` with classmethod `Term.of(display: str, mode: str = "word", weight: int = 1) -> Term` (`needle = normalize(display.strip())`).
- `@dataclass(frozen=True) ListRule(list_id: int, include: tuple[Term, ...], exclude: tuple[Term, ...])`.
- `@dataclass(frozen=True) RuleSet(lists: tuple[ListRule, ...], keep_all: bool = False)` with property `has_include_terms -> bool`.
- `@dataclass(frozen=True) MatchResult(terms: tuple[str, ...], score: int, list_ids: tuple[int, ...])`.
- `term_in(term: Term, normalized_text: str) -> bool` — port of v1 `_whole_word_contains` (`app/matching.py`) for `word`; substring for `contains`; an empty needle never matches.
- `match(rule_set: RuleSet, title: str, text: str) -> MatchResult | None` — normalizes title and text once. `keep_all` → `MatchResult((), 0, ())`. A list matches when at least one include term is in the title or the text and none of its own exclude terms is. `None` when no list matches. `terms`: display text of matched include terms, de-duplicated by (needle, mode), in list order then term order. `score`: sum of weights over those unique terms. `list_ids`: ids of matching lists.

- [ ] **Step 1: Failing tests** (table-driven, literal expectations): `("ai", "word")` with "Email from support" → None and with "New AI policy" → match; `("data breach", "word")` with "a data breach." → match and "metadata breachy" → None; `("CVE-", "contains")` with "Patch for cve-2026-1234" → match; `("STRASSE", "word")` with "Straße closed" → match; `("café", "word")` with "café opens" → match; `("ai", "word")` with "ＡＩ ethics" → match; list A (include "exim", exclude "webinar") and list B (include "webinar") with "Exim webinar" → `MatchResult(("webinar",), 1, (B,))`; A alone with "Exim webinar" → None; `keep_all=True` with empty lists → `MatchResult((), 0, ())`; empty rule set → None and `has_include_terms is False`; weights "exim" 3 and "rce" 2, "Exim RCE" → score 5; the same term in two matching lists is counted once; term only in the text → match.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** `run-v2-tests.sh` → pass; ruff clean. **Step 5:** Commit `Add the literal matching engine with self-contained wordlists`.

### Task 3: Wordlists and the general list

**Files:** Create `rssphaser/filtering/models.py`, `rssphaser/filtering/services.py`, `rssphaser/filtering/admin.py`, migrations; modify `rssphaser/accounts/models.py` (`Workspace.general_list`), `rssphaser/accounts/services.py` (`ensure_personal_workspace` creates it), new accounts migration; tests `rssphaser/filtering/tests/test_models.py`, `test_services.py`.

**Interfaces:**
- Consumes: `Term`, `ListRule`, `RuleSet`, `normalize` (Task 2); `Workspace`, `ensure_personal_workspace` (M1).
- Produces:
  - `KeywordList`: `workspace` (FK, `CASCADE`, `related_name="keyword_lists"`), `name` (`CharField(100)`), `name_key` (`ExactCharField(max_length=100)` from `rssphaser.core.fields`, `editable=False`, `normalize(name.strip())` set in `save()`; forms check uniqueness against it themselves, because `editable=False` fields skip form validation), `created_at`; `UniqueConstraint(fields=["workspace", "name_key"], name="unique_keyword_list_name_per_workspace")`.
  - `Keyword`: `keyword_list` (FK, `CASCADE`, `related_name="keywords"`), `term` (`CharField(512)`), `mode` (`word`/`contains`, default `word`), `kind` (`include`/`exclude`, default `include`), `weight` (`PositiveSmallIntegerField`, default 1, validators 1–10), `enabled` (True), `created_at`. `clean()` rejects a term that is empty after stripping or whose normalized form contains no alphanumeric character.
  - `Workspace.general_list`: `OneToOneField(KeywordList, null=True, blank=True, on_delete=SET_NULL, related_name="+")`.
  - `services.ensure_general_list(workspace) -> KeywordList` (creates "General" when missing); `ensure_personal_workspace` calls it.
  - `services.compile_lists(lists: Iterable[KeywordList], *, keep_all: bool = False) -> RuleSet` (enabled keywords only; expects prefetched `keywords`).

- [ ] **Step 1: Failing tests** — `test_personal_workspace_has_general_list` (name "General"); `test_list_names_unique_per_workspace_ignoring_case` ("Linux" then "linux" → IntegrityError); `test_same_name_in_two_workspaces_allowed`; `test_term_without_letters_or_digits_is_rejected` ("  ", "!!!", "--" → ValidationError; "C++" and "CVE-" accepted); `test_compile_skips_disabled_and_maps_kinds`; `test_compile_query_count` (3 lists × 10 keywords compiled with `prefetch_related("keywords")` in at most 2 queries, `django_assert_max_num_queries`).
- [ ] **Step 2–5:** Run → FAIL; implement; migrations (`makemigrations filtering accounts`); `run-v2-tests.sh` → pass; commit `Add wordlists with a general list per workspace`.

### Task 4: Safe HTTP client

**Files:** Create `rssphaser/sources/__init__.py`, `rssphaser/sources/apps.py` (`name = "rssphaser.sources"`, `label = "sources"`), `rssphaser/sources/http.py`, `rssphaser/sources/tests/__init__.py`, `rssphaser/sources/tests/test_http.py`; modify settings (`INSTALLED_APPS`), `requirements/base.in` (add `urllib3==2.8.0`, `certifi==2026.11.20`) and re-lock both requirement files with the M1 Task 1 commands.

**Interfaces — Produces (in `http.py`):**
- `@dataclass(frozen=True) HttpResult(status: int, headers: dict[str, str], body: bytes, final_url: str)` (header names lower-cased).
- Exceptions, all subclasses of `FetchError(Exception)`: `BlockedUrlError`, `BlockedAddressError`, `TooManyRedirectsError`, `ResponseTooLargeError`, `FetchTimeoutError`, `FetchConnectionError`. Messages never contain response bodies.
- `class SafeHttpClient(*, max_bytes: int = 10 * 1024 * 1024, max_redirects: int = 5, allow_private_networks: bool = False, resolver: Callable = socket.getaddrinfo, sleep: Callable = time.sleep)` with `get(url: str, *, etag: str | None = None, last_modified: str | None = None, headers: dict | None = None) -> HttpResult`.
- Behaviour: scheme must be `http`/`https` (else `BlockedUrlError`); resolve the host with `resolver`; refuse unless every address is globally routable (`ipaddress.ip_address(a).is_global` and not multicast) unless `allow_private_networks`; connect to the validated address with urllib3 (`HTTPSConnectionPool(address, port, server_hostname=host, assert_hostname=host, cert_reqs="CERT_REQUIRED", ca_certs=certifi.where())` or `HTTPConnectionPool`), sending `Host: host`; never follow redirects inside urllib3 — handle 301/302/303/307/308 manually, validating each target the same way; stream the body and raise `ResponseTooLargeError` as soon as it passes `max_bytes`; send `User-Agent`, `If-None-Match`, `If-Modified-Since`; timeouts connect 10 s, read 20 s, overall 60 s; retry connection errors and timeouts 3 times with `sleep(1)` then `sleep(2)`; HTTP error statuses are returned, not raised.

- [ ] **Step 1: Failing tests** (no outside network; a stdlib `http.server` in a thread on 127.0.0.1 for functional cases, used with `allow_private_networks=True`):
  - `test_rejects_non_http_schemes` (`ftp://`, `file:///etc/passwd`, `javascript:alert(1)` → `BlockedUrlError`);
  - `test_blocks_private_addresses` — parametrized resolved addresses `127.0.0.1`, `10.1.2.3`, `172.16.0.5`, `192.168.1.1`, `169.254.169.254`, `100.64.0.1`, `0.0.0.0`, `::1`, `fd00::1` with a fake resolver → `BlockedAddressError` and no connection attempted;
  - `test_blocks_when_any_address_is_private` (one public plus one private address);
  - `test_returns_body_and_sends_headers` (server records User-Agent, If-None-Match, If-Modified-Since);
  - `test_returns_304_without_body`;
  - `test_response_too_large_stops_reading` (server streams 11 MB; the client raises before reading it all);
  - `test_too_many_redirects` (6 hops → `TooManyRedirectsError`);
  - `test_each_redirect_hop_is_validated` (3 hops; resolver spy called once per hop);
  - `test_redirect_to_private_address_is_blocked` (client with `allow_private_networks=False`, fake resolver: first host public and served by the local test server through an injected connection, redirect target resolving to `10.0.0.1` → `BlockedAddressError`; if injecting the connection is impractical, unit-test the redirect validation function directly and say so in the report);
  - `test_ignores_proxy_environment` (`HTTPS_PROXY`/`HTTP_PROXY` set to a dead proxy; the local request still succeeds);
  - `test_retries_connection_errors` (closed port; 3 attempts; `sleep` called with 1 then 2; `FetchConnectionError`).
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock; `run-v2-tests.sh` → pass; commit `Add a safe HTTP client that refuses private addresses`.

### Task 5: Sources, subscriptions and the adapter interface

**Files:** Create `rssphaser/sources/models.py`, `rssphaser/sources/adapters/__init__.py`, `rssphaser/sources/adapters/base.py`, `rssphaser/sources/services.py`, `rssphaser/sources/admin.py`, migrations, `rssphaser/sources/tests/test_sources.py`.

**Interfaces:**
- Consumes: `SafeHttpClient`, `HttpResult` (Task 4); `KeywordList` (Task 3); `InstanceSettings` (Task 1).
- Produces:
  - `Source`: `kind` (`CharField(32)`), `config` (`JSONField`), `fetch_key` (`CharField(64)`, unique), `display_url` (`CharField(2048)`, blank), `etag` (`CharField(512)`, blank), `last_modified` (`CharField(255)`, blank), `cursor` (`JSONField`, default `dict`), `interval_minutes` (null = instance default), `next_poll_at` (indexed, null), `consecutive_failures` (0), `last_polled_at` (null), `last_status` (`never`/`ok`/`not_modified`/`error`, default `never`), `last_error` (`TextField`, blank), `last_duration_ms` (null), `last_new_items` (0), `skipped_by_flood_guard` (0), `created_at`.
  - `Subscription`: `workspace` (FK, `CASCADE`, `related_name="subscriptions"`), `source` (FK, `CASCADE`, `related_name="subscriptions"`), `label` (`CharField(255)`), `enabled` (True), `use_general_list` (True), `keep_all_items` (False), `keyword_lists` (M2M `KeywordList`, blank, `related_name="subscriptions"`), `created_at`; `UniqueConstraint(fields=["workspace", "source"], name="unique_subscription_per_workspace")`.
  - `adapters/base.py`: `@dataclass NormalizedItem(dedup_id: str, title: str, link: str, html: str, text: str, author: str = "", published: datetime | None = None, identifiers: tuple[str, ...] = (), extra: dict = field(default_factory=dict))`; `@dataclass FetchResult(status: str, items: list[NormalizedItem] = [], state: dict = {}, error: str = "", retry_after_seconds: int | None = None)` (use `field(default_factory=…)`); abstract `SourceAdapter` with `kind`, `label`, `minimum_interval_minutes`, `config_form_class() -> type[forms.Form]`, `canonical_config(raw: dict) -> dict` (raises `ValidationError`), `display_url(config: dict) -> str`, `fetch(source: Source, http: SafeHttpClient) -> FetchResult`; `fetch_key(kind: str, canonical: dict) -> str`.
  - `adapters/__init__.py`: `register_adapter(adapter) -> None`, `all_adapters() -> dict[str, SourceAdapter]` (built-ins plus entry points in group `rssphaser.source_adapters`, loaded once), `enabled_adapters() -> dict[str, SourceAdapter]` (built-ins filtered by `InstanceSettings.adapter_<kind>_enabled`; installed third-party adapters count as enabled), `get_adapter(kind) -> SourceAdapter` (`UnknownAdapterError`).
  - `services.subscribe(workspace, kind: str, raw_config: dict, *, label: str = "") -> Subscription` (`AdapterDisabledError` when not enabled; shared `Source` by fetch key, `next_poll_at = now` when created; existing subscription returned unchanged); `services.lists_for(subscription) -> list[KeywordList]` (general list first when `use_general_list`, then attached lists, no duplicates); `services.rule_set_for(subscription) -> RuleSet` (via `compile_lists`).

- [ ] **Step 1: Failing tests** with a fake adapter registered through `register_adapter` in a fixture: `test_fetch_key_is_stable` (literal SHA-256 hex for `fetch_key("fake", {"b": 2, "a": 1})`, computed by hand in the test file as a constant); `test_two_workspaces_share_one_source`; `test_subscribing_twice_returns_same_subscription`; `test_disabled_adapter_is_refused`; `test_unknown_kind_is_refused`; `test_lists_for_respects_general_switch`; `test_rule_set_for_keep_all`.
- [ ] **Step 2–5:** Run → FAIL; implement; migrations; `run-v2-tests.sh` → pass; commit `Add shared sources, subscriptions and the adapter interface`.

### Task 6: RSS adapter and content helpers

**Files:** Create `rssphaser/sources/content.py`, `rssphaser/sources/adapters/rss.py`, fixtures `rssphaser/sources/tests/fixtures/{rss2.xml,atom.xml,no_guid.xml,page_with_feeds.html}`, `rssphaser/sources/tests/test_content.py`, `test_rss.py`; modify `requirements/base.in` (add `feedparser==6.0.14`, `nh3==0.3.8`) and re-lock; register the adapter in `adapters/__init__.py`.

**Interfaces — Produces:**
- `content.py`: `sanitize_html(html: str) -> str` (nh3 allow-list: tags `a abbr b blockquote br code em h1 h2 h3 h4 h5 h6 i img li ol p pre strong table tbody td th thead tr ul`; attributes `a: href, title` and `img: src, alt, title`; `url_schemes={"http", "https"}`; `link_rel="noopener noreferrer"`); `html_to_text(html: str) -> str` (`html.unescape(nh3.clean(html, tags=set()))`, whitespace collapsed); `safe_link(url: str) -> str` (http/https or empty string); `canonical_url(url: str) -> str` (lower-case scheme and host, drop fragment and default port, drop `utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, sort the remaining query parameters); `url_hash(url: str) -> str` (SHA-256 hex); `extract_identifiers(text: str) -> tuple[str, ...]` (fixed patterns `\bCVE-\d{4}-\d{4,}\b` (case-insensitive, returned upper-case) and `\bGHSA(?:-[23456789cfghjmpqrvwx]{4}){3}\b` (case-insensitive, returned as `GHSA-` plus lower-case body); order of first appearance; at most 50); `content_hash(title: str, link: str, text: str) -> str` (SHA-256 hex of the three joined by `"\n"`); `discover_feeds(html: str, base_url: str) -> list[str]` (stdlib `html.parser`; `<link rel="alternate">` with type `application/rss+xml` or `application/atom+xml`; resolved with `urljoin`; http/https only; de-duplicated; at most 10).
- `adapters/rss.py`: `RssAdapter` (`kind="rss"`, `label="RSS or Atom feed"`, `minimum_interval_minutes=5`, config `{"url": …}`; canonical form: stripped, http/https required, lower-case scheme and host, default port and fragment removed). `fetch()`: conditional GET with the source's `etag`/`last_modified`; `304` → `FetchResult("not_modified")`; status ≥ 400 → `FetchResult("error", error=f"HTTP {status}", retry_after_seconds=<Retry-After seconds when present>)`; feedparser `bozo` with no entries → `error="malformed feed: <exception class name>"`; else items via `normalize_entry`, state `{"etag", "last_modified"}` from response headers.
- `normalize_entry(entry) -> NormalizedItem`: `dedup_id` per the v1 rule; title; body from `content[0].value`, else `summary`, else `description` (v1 `_entry_body`); `html = sanitize_html(body)`; `text = html_to_text(body)[:100_000]`; `link = safe_link(entry.link)`; `author`; `published` from `published_parsed` or `updated_parsed` as aware UTC (v1 `_struct_to_datetime`); `identifiers = extract_identifiers(title + "\n" + text)`.

- [ ] **Step 1: Failing tests** — dedup parity: guid `urn:test:1` → the SHA-256 hex of `"urn:test:1"` written as a literal; no guid with link `https://example.org/a` and title `T` → literal SHA-256 hex of `"https://example.org/a\nT"`; RSS 2.0 and Atom fixtures parse to the expected titles, links and dates; `<script>` content and `onclick` removed and `javascript:` links dropped by `sanitize_html`; `html_to_text("<p>a &amp; b</p>") == "a & b"`; `safe_link("javascript:alert(1)") == ""`; `extract_identifiers("cve-2026-12345 and GHSA-4FGH-6PQR-7VWX") == ("CVE-2026-12345", "GHSA-4fgh-6pqr-7vwx")`; `canonical_url("HTTPS://Example.org:443/a?b=2&utm_source=x&a=1#frag") == "https://example.org/a?a=1&b=2"`; fake HTTP client results for 304, 500 (with `Retry-After: 120` → 120) and malformed XML; `discover_feeds` finds both feed links in the HTML fixture and resolves a relative `href`.
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock; `run-v2-tests.sh` → pass; commit `Add the RSS adapter with sanitization and identifier extraction`.

### Task 7: GitHub Security Advisories adapter and live check

**Files:** Create `rssphaser/sources/adapters/github_advisories.py`, fixtures `rssphaser/sources/tests/fixtures/github_page1.json`, `github_page2.json`, `rssphaser/sources/tests/test_github_advisories.py`, `rssphaser/sources/management/commands/check_adapters.py`, `.github/workflows/live-check.yml`; modify settings (`GITHUB_TOKEN = env.secret("GITHUB_TOKEN")`), register the adapter; modify `CONTRIBUTING.md` (new section "Writing a source adapter": the interface, registration through the `rssphaser.source_adapters` entry point group, tests on recorded fixtures, no network in CI).

**Facts (from PyGithub 2.11.0, which wraps this endpoint):** `GET /advisories` takes `type`, `ghsa_id`, `cve_id`, `ecosystem`, `severity`, `cwes`, `is_withdrawn`, `affects`, `published`, `updated`, `modified`, `before`, `after`, `sort`, `direction`, `per_page`; pagination follows the `Link` header (`rel="next"`). Advisory fields: `ghsa_id`, `cve_id`, `url`, `html_url`, `summary`, `description`, `type`, `severity`, `identifiers`, `references`, `published_at`, `updated_at`, `github_reviewed_at`, `nvd_published_at`, `withdrawn_at`, `vulnerabilities` (each with `package.ecosystem`, `package.name`, `vulnerable_version_range`, `first_patched_version`), `cvss`, `cvss_severities`, `cwes`, `epss`, `credits`. The `sort` values and rate limits are not confirmed here; the live check confirms them.

**Interfaces — Produces:** `GitHubAdvisoriesAdapter` (`kind="github_advisories"`, `label="GitHub Security Advisories"`, `minimum_interval_minutes=30`). Config `{"ecosystem", "severity", "type"}`: `type` ∈ `reviewed` (default), `malware`, `unreviewed`; `severity` ∈ "", `low`, `medium`, `high`, `critical`; `ecosystem` ∈ "", `actions`, `composer`, `erlang`, `go`, `maven`, `npm`, `nuget`, `other`, `pip`, `pub`, `rubygems`, `rust`, `swift`; at least one of `ecosystem`/`severity` required; empty values dropped from the canonical form. `fetch()`: `GET https://api.github.com/advisories` with those filters plus `sort=updated`, `direction=desc`, `per_page=100`; headers `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `Authorization: Bearer <GITHUB_TOKEN>` only when set; follow `Link` `rel="next"` for at most 5 pages; stop at the first advisory whose `updated_at` is not newer than `cursor["updated_since"]` (first poll: now − 7 days); new cursor = newest `updated_at` seen; a `403`/`429` with `x-ratelimit-remaining: 0` → `error="GitHub rate limit reached"`, `retry_after_seconds` from `x-ratelimit-reset`. Item: `dedup_id = ghsa_id`; `title = summary`; `link = html_url`; `text` = summary, description, `Severity: …`, and one `Affected: ecosystem/name range (fixed in version)` line per vulnerability; `html` = escaped paragraphs of that text; `identifiers` = GHSA id and CVE id when present; `published = published_at`; `author = "GitHub Advisory Database"`; `extra = {"severity", "updated_at", "withdrawn": bool(withdrawn_at), "cvss_score": cvss.score when present}`.
- `manage.py check_adapters [--live]`: without `--live`, validates each enabled adapter's sample configuration; with `--live`, fetches one page per enabled adapter through `SafeHttpClient` and prints the item count and first title; exit code 1 on any error. `.github/workflows/live-check.yml`: `workflow_dispatch` plus weekly schedule, Python 3.15, runs `check_adapters --live` with `GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}` and `ADAPTER_GITHUB_ADVISORIES_LIVE=1`.

- [ ] **Step 1: Failing tests** — filters and headers sent (fake client records the URL and headers); the token header appears only when `GITHUB_TOKEN` is set; two pages followed through `Link`; stop at the cursor; the first poll asks for 7 days; rate limit → error with retry seconds; withdrawn advisory flagged; item mapping (title, link, identifiers, affected lines); canonical config refuses an empty filter set.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` → pass; commit `Add the GitHub Security Advisories adapter and a live adapter check`.

### Task 8: Articles, recent items and the inbox model

**Files:** Create `rssphaser/articles/{__init__,apps,models}.py` (`label = "articles"`), migrations, `rssphaser/articles/tests/test_models.py`; modify settings.

**Interfaces — Produces:**
- `Article`: `source` (FK, `CASCADE`), `dedup_id` (`CharField(255)`), `canonical_url` (`CharField(2048)`, blank), `canonical_url_hash` (`CharField(64)`, indexed, blank), `identifiers` (`JSONField`, default `list`), `title` (`CharField(1024)`), `link` (`CharField(2048)`, blank), `html` (`TextField`, blank), `text` (`TextField`, blank), `author` (`CharField(255)`, blank), `published_at` (null), `fetched_at`, `updated_at` (null), `content_hash` (`CharField(64)`), `withdrawn` (False), `extra` (`JSONField`, default `dict`); `UniqueConstraint(fields=["source", "dedup_id"], name="unique_article_per_source")`; index on `published_at`.
- `RecentItem`: `source` (FK, `CASCADE`), `dedup_id` (`CharField(255)`), `title` (`CharField(1024)`), `excerpt` (`TextField`, at most 4,000 characters stored), `link`, `published_at` (null), `fetched_at` (indexed); `UniqueConstraint(fields=["source", "dedup_id"], name="unique_recent_item_per_source")`.
- `InboxItem`: `workspace` (FK, `CASCADE`, `related_name="inbox_items"`), `article` (FK, `CASCADE`, `related_name="inbox_items"`), `subscription` (FK, null, `SET_NULL`), `matched_terms` (`JSONField`, default `list`), `score` (0), `matched_at`; `UniqueConstraint(fields=["workspace", "article"], name="unique_inbox_item_per_workspace")`; index on (`workspace`, `-matched_at`).
- `InboxMark`: `user` (FK, `CASCADE`), `item` (FK `InboxItem`, `CASCADE`, `related_name="marks"`), `read_at` (null), `dismissed_at` (null); `UniqueConstraint(fields=["user", "item"], name="unique_inbox_mark_per_user")`.

- [ ] **Step 1: Failing tests** — each unique constraint raises IntegrityError on a duplicate; deleting a source cascades to its articles and inbox items; deleting a subscription keeps the inbox item with `subscription=None`.
- [ ] **Step 2–5:** Run → FAIL; implement; migrations; `run-v2-tests.sh` → pass; commit `Add articles, recent items and the inbox model`.

### Task 9: Ingestion pipeline and retention

**Files:** Create `rssphaser/sources/pipeline.py`, `rssphaser/sources/scheduling.py`, `rssphaser/sources/retention.py`, `rssphaser/sources/tests/test_pipeline.py`, `test_scheduling.py`, `test_retention.py`.

**Interfaces:**
- Consumes: Tasks 1–8.
- Produces:
  - `scheduling.next_poll_at(*, now: datetime, interval_minutes: int, minimum_minutes: int, failures: int, retry_after_seconds: int | None, jitter: float) -> datetime` — `base = max(interval, minimum)`; on failure `min(base × 2**failures, 360)`; `retry_after` wins when longer; then `× (1 + jitter)`, with `0 ≤ jitter ≤ 0.1` supplied by the caller.
  - `@dataclass PollOutcome(status: str, new_articles: int, new_inbox_items: int, skipped_by_flood_guard: int, error: str = "")`.
  - `pipeline.poll_source(source_id: int, *, http: SafeHttpClient | None = None, now: datetime | None = None, rng: random.Random | None = None) -> PollOutcome` — loads the source and its enabled subscriptions in active workspaces (owner `is_active`); calls the adapter; records health, state, `consecutive_failures`, `next_poll_at`; upserts `RecentItem` rows; compiles each subscription's rule set once; matches each item; creates or updates `Article` (a changed `content_hash` updates fields and sets `updated_at`); creates `InboxItem` rows with `bulk_create(ignore_conflicts=True)` (primary keys re-read by `(source, dedup_id)`); applies the flood guard per source; records one `article.matched` event per workspace with the new item ids. A `FetchError` from the client becomes an `error` outcome with the exception message.
  - `retention.prune(*, now: datetime | None = None) -> dict[str, int]` — inbox items older than `retention_inbox_days` or beyond `retention_inbox_max_items` per workspace (newest kept); recent items older than `recent_item_days`; articles with no inbox items; processed events older than 30 days.

- [ ] **Step 1: Failing tests** (fake adapter, fixed `now`, `random.Random(0)`):
  - `test_two_workspaces_same_source_get_their_own_matches`;
  - `test_keep_all_items_takes_everything`;
  - `test_no_include_terms_matches_nothing`;
  - `test_changed_content_updates_article`;
  - `test_not_modified_keeps_state_and_schedules_next`;
  - `test_blocked_source_records_error_and_backs_off` (fake client raising `BlockedAddressError`; `last_status == "error"`, failure count 1, next poll 30 min later for a 15-minute interval with zero jitter);
  - `test_flood_guard_caps_new_inbox_items` (cap 3, 5 matching items → 3 created, `skipped_by_flood_guard == 2`);
  - `test_inactive_owner_gets_nothing`;
  - `test_event_recorded_per_workspace`;
  - `scheduling` table: success, failures 1/2/10 (capped at 360), retry-after longer, jitter 0.1;
  - `retention`: age, count per workspace, orphan articles, recent items, events.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` → pass; commit `Add the ingestion pipeline, poll scheduling and retention`.

### Task 10: The scheduler process

**Files:** Create `rssphaser/sources/management/commands/run_scheduler.py`, `rssphaser/sources/scheduler.py`, `rssphaser/sources/tests/test_scheduler.py`; modify `requirements/base.in` (add `APScheduler==3.11.3`) and re-lock; modify `compose.v2.yml` (add the `scheduler` service).

**Interfaces — Produces:** `scheduler.Runner(holder: str, *, fetch_workers: int)`: `tick(now=None) -> int` (renews the lease; when not the holder returns 0; else submits each due source (`next_poll_at <= now`, at least one enabled subscription, not already in flight) to the fetch pool and returns how many it submitted); `heartbeat(now=None)` (writes `InstanceSettings.scheduler_heartbeat_at`); `shutdown()` (stops the pools and releases the lease). `run_scheduler` builds a `BlockingScheduler` (UTC) with executors `default` (`ThreadPoolExecutor(4)`) and `fetch` (`ThreadPoolExecutor(FETCH_WORKERS)`), jobs `tick` every 30 s, `heartbeat` every 60 s, `retention` daily at 03:15 UTC (runs `retention.prune()` and then Django's `clearsessions` command, since sessions live in the database), each `max_instances=1`, `coalesce=True`; SIGTERM/SIGINT stop it cleanly (as v1 `scheduler_main.py` does). Holder name: `<hostname>:<pid>`. Compose `scheduler` service: same image, `command: ["python", "manage.py", "run_scheduler"]`, depends on `migrate`, `restart: unless-stopped`, one replica.

- [ ] **Step 1: Failing tests** — `test_second_runner_does_not_poll_while_lease_held`; `test_runner_takes_over_after_expiry`; `test_in_flight_source_not_submitted_twice`; `test_only_due_sources_with_subscriptions_are_submitted`; `test_heartbeat_written`; `test_shutdown_releases_lease`; `test_retention_job_also_clears_expired_sessions`. Use an injected executor stub that records submissions; no real threads.
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock; YAML parse check of `compose.v2.yml`; `run-v2-tests.sh` → pass; commit `Add the scheduler process with a database lease`.

### Task 11: Feed links and feeds

**Files:** Create `rssphaser/feeds/{__init__,apps,models,services,views,urls,builder}.py` (`label = "feeds"`), migrations, `rssphaser/core/gunicorn_logging.py`, tests `rssphaser/feeds/tests/test_feeds.py`, `rssphaser/core/tests/test_gunicorn_logging.py`; modify settings, `rssphaser/urls.py`, `Dockerfile.v2` (gunicorn `--logger-class rssphaser.core.gunicorn_logging.RedactingLogger`).

**Interfaces — Produces:**
- `FeedLink`: `user` (FK, `CASCADE`), `workspace` (FK, `CASCADE`), `label` (`CharField(100)`), `token_hash` (`CharField(64)`, unique), `scope` (`inbox`), `created_at`, `last_used_at` (null), `revoked_at` (null).
- `services.create_feed_link(user, workspace, label: str) -> tuple[FeedLink, str]` (returns the plain token once); `services.resolve(token: str) -> FeedLink | None` (hash lookup, not revoked; updates `last_used_at` at most once per hour); `services.revoke(link) -> None`.
- `builder.build_rss(workspace, *, base_url: str, title: str) -> bytes` — port of v1 `build_feed_xml` (`app/feed.py`) using Django's `django.utils.feedgenerator.Rss201rev2Feed` (verified on Django 6.1.4: `unique_id_is_permalink=False` writes `<guid isPermaLink="false">`, `author_name` writes `dc:creator`), subclassed so that an item without an http/https link gets no `<link>` element: the workspace's inbox items, newest first by article `published_at` (undated last) then `matched_at`, capped at 200; item `guid` = `article.dedup_id` (not a permalink), as v1; `pubDate` = `published_at`, else the item's `matched_at`; category = the subscription label; description = sanitized article HTML.
- Views: `GET /f/<token>/rss.xml` (`feed_rss`; unknown or revoked → 404); `GET /feed.xml` (`legacy_feed`; `InstanceSettings.legacy_feed_user`'s personal workspace, 404 when unset). Both: `ETag` = SHA-256 hex of `"<newest matched_at ISO>:<item count>:<workspace id>"` computed with one aggregate query before building; `If-None-Match` match → `304`; `Last-Modified`; `Referrer-Policy: no-referrer`; `Content-Type: application/rss+xml; charset=utf-8`.
- `gunicorn_logging.redact(path: str) -> str` replaces `/f/<token>/` with `/f/[redacted]/`; `RedactingLogger(gunicorn.glogging.Logger)` applies it to access log lines.

- [ ] **Step 1: Failing tests** — `test_token_stored_only_as_hash`; `test_revoked_link_is_404`; `test_feed_lists_own_workspace_only`; `test_feed_caps_200_newest_first`; `test_undated_items_sort_last`; `test_guid_is_dedup_id`; `test_etag_304`; `test_etag_changes_after_new_match`; `test_legacy_feed_serves_legacy_user` and `test_legacy_feed_404_when_unset`; `test_referrer_policy_no_referrer`; `test_item_without_link_has_no_link_element`; `test_redact_replaces_token` (`redact("/f/abcDEF123_-x/rss.xml") == "/f/[redacted]/rss.xml"`).
- [ ] **Step 2–5:** Run → FAIL; implement; migrations; `run-v2-tests.sh` → pass; commit `Add private feed links, feeds with entity tags and the legacy feed`.

### Task 12: Wordlist screens

**Files:** Create `rssphaser/filtering/views.py`, `rssphaser/filtering/forms.py`, `rssphaser/filtering/urls.py`, templates `rssphaser/templates/filtering/{list,detail,_terms,_test_result}.html`, `rssphaser/filtering/tests/test_views.py`; modify `rssphaser/urls.py`, the navigation in `base.html` (add Wordlists).

**Interfaces — Produces (URL names in parentheses, all under `/w/<slug>/wordlists/`, member role or higher):** `""` (`wordlist_list`: lists with term counts and "used by" counts; create form); `"<int:pk>/"` (`wordlist_detail`: terms table with mode, kind, weight, enabled; add-term form; bulk paste of one term per line, each validated as in Task 3, reporting rejected lines; rename; delete with a "used by" warning that detaches it from subscriptions); `"<int:pk>/terms/<int:term_pk>/"` (POST edit, toggle, delete; htmx partial responses); `"<int:pk>/test/"` (`wordlist_test`: counts and up to 20 sample matches from the workspace's subscribed sources' recent items of the last 7 days, newest 5,000 excerpts at most, using `match()` with this list alone). The general list cannot be deleted or renamed.

- [ ] **Step 1: Failing tests** — create list; duplicate name (any case) → form error, not 500; add, toggle, edit, delete terms; bulk paste with one invalid line reports it and saves the rest; test preview counts known recent items; another workspace's list → 404; general list delete refused; every page has the CSP header and no inline script or style.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` → pass; commit `Add wordlist screens with a seven-day test preview`.

### Task 13: Source screens and OPML

**Files:** Create `rssphaser/sources/views.py`, `rssphaser/sources/forms.py`, `rssphaser/sources/urls.py`, `rssphaser/sources/opml.py`, templates `rssphaser/templates/sources/{list,new,detail,_health,_test_result,_discovered}.html`, tests `rssphaser/sources/tests/test_views.py`, `test_opml.py`; modify `requirements/base.in` (add `defusedxml==0.7.1`) and re-lock; navigation (add Sources).

**Interfaces — Produces (under `/w/<slug>/sources/`):** `""` (`source_list`: subscriptions with label, kind, health dot, last poll, last error, new items); `"new/"` (`source_new`: choose an enabled kind; RSS form takes a URL — when the response is HTML, offer the feeds found by `discover_feeds`; GitHub form takes the filters; creation through `subscribe()`); `"<int:pk>/"` (`source_detail`: label, enabled, "Also apply my general list", "Keep every item", attach/detach wordlists, health, unsubscribe); `"<int:pk>/test/"` (`source_test`: counts and samples from this source's recent items against its current rule set); `"opml/"` (`opml_export`: OPML 2.0 of the workspace's RSS subscriptions); `"opml/import/"` (`opml_import`: POST file at most 1 MB, parsed with `defusedxml.ElementTree`, `outline` elements with `xmlUrl` subscribed as RSS, reports created/skipped/invalid counts).
- `opml.export_opml(subscriptions) -> bytes`; `opml.parse_opml(data: bytes) -> list[tuple[str, str]]` (title, url).

- [ ] **Step 1: Failing tests** — subscribe RSS by URL; HTML page → discovered feeds offered; GitHub form refuses empty filters; toggles persist; attach/detach lists; test preview; unsubscribe keeps inbox items; OPML round trip; OPML with an XML entity expansion attack is refused (defusedxml raises; view reports invalid file); file over 1 MB refused; other workspace → 404.
- [ ] **Step 2–5:** Run → FAIL; implement; re-lock; `run-v2-tests.sh` → pass; commit `Add source screens with feed discovery and OPML import and export`.

### Task 14: Inbox, feed link settings and starter packs

**Files:** Create `rssphaser/articles/views.py`, `rssphaser/articles/urls.py`, templates `rssphaser/templates/articles/{inbox,_item,_preview}.html`, `rssphaser/static/js/inbox.js`, `rssphaser/feeds/views_settings.py`, templates `rssphaser/templates/feeds/settings.html`, `rssphaser/core/starter.py`, `rssphaser/core/management/commands/seed_starter_pack.py`, tests `rssphaser/articles/tests/test_inbox.py`, `rssphaser/feeds/tests/test_settings_views.py`, `rssphaser/core/tests/test_starter.py`; modify the dashboard checklist (`core/dashboard.html`, live counts), navigation (Inbox first), `rssphaser/urls.py`.

**Interfaces — Produces:**
- `/w/<slug>/inbox/` (`inbox`): the workspace's inbox items for the current user, newest first (article `published_at`, undated last, then `matched_at`), 50 per page, excluding items the user dismissed; filters `source`, `list`, `q` (case-insensitive contains on title and text), `unread=1`, `days` (1/7/30); unread marker, matched-term chips, source, age, score; bulk POST `read`/`dismiss`; per-item read, dismiss and undo (htmx); `/w/<slug>/inbox/<int:pk>/` (`inbox_preview`: sanitized HTML and an "Open original" link only when http/https; marks read). `inbox.js` (static file, no inline script): keyboard shortcuts `j`/`k` move, `o` opens the preview, `r` marks read, `d` dismisses.
- `/settings/feeds/` (`feed_settings`): the user's feed links per workspace, create (shows the full URL once: `PUBLIC_BASE_URL + /f/<token>/rss.xml`), revoke.
- `starter.load_starter_pack(path: str) -> StarterPack` (reads v1-format `config.yaml`: `sources` with name/url/enabled and `keywords` with term/mode/enabled); `starter.apply_starter_pack(workspace, pack) -> tuple[int, int]` (subscribes enabled sources as RSS and adds enabled keywords to the general list; idempotent); command `seed_starter_pack --workspace <slug> [--config config.yaml]`; the dashboard offers "Add starter sources" (POST) while the workspace has no subscriptions.

- [ ] **Step 1: Failing tests** — `test_inbox_lists_newest_first_and_paginates`; `test_inbox_orders_undated_last`; filters; read/dismiss per user (another member's marks do not affect mine); undo; preview hides a `javascript:` link and marks read; another workspace → 404; feed link created and shown once, then only the label; revoke; starter pack idempotent and matches v1 `config.yaml` (5 sources and 6 keywords from the repository's file); dashboard counts.
- [ ] **Step 2–5:** Run → FAIL; implement; `run-v2-tests.sh` → pass; browser test extended to the inbox at both widths; commit `Add the inbox, feed link settings and starter packs`.

---

## End of M2

- All CI jobs green; the branch pushed; whole-milestone review done.
- Not verified here and checked by the live-check workflow: GitHub's `sort` values and rate limits.
- Ruling made while finalizing this plan: feeds use Django's feed generator instead of feedgen (Task 11). It removes feedgen and its lxml dependency, whose binary wheels for Python 3.15 were not confirmed; v1's item identifiers (`guid`, not a permalink) are kept. Cost if wrong: small; only the XML formatting differs from v1.
- Known limitation to document: outbound HTTP proxies are not supported in v2.0 (v1 honored `HTTP(S)_PROXY`); confirm with the maintainer whether production needs one.
