# M7 — v2.3.0 More Signal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bring in two structured vulnerability sources, the CISA Known Exploited Vulnerabilities (KEV) catalog and the NVD CVE API. Use what they say to rank the inbox: an "actively exploited" badge, a severity badge and a fixed priority bonus. Show when other sources reported the same thing ("also reported by N sources"). Let a collection owner share one collection through its own revocable feed link.

**Architecture:**
- Two adapters in `rssphaser/sources/adapters/`: `cisa_kev.py` and `nvd.py` (with `nvd_records.py` for turning one CVE record into an item). They follow `github_advisories.py`: an injectable clock, the shared `SafeHttpClient`, errors as results, a 7-day first-poll lookback.
- **Vulnerability facts** (KEV membership, severity) live in one small table, `articles.VulnerabilityInfo`, keyed by identifier (a CVE id, or a GHSA id). The adapters do not write to it. They return facts in two new `FetchResult` fields, and the pipeline stores them in the poll's transaction, for **every** fetched record, matched or not. Pages read the table when they render; nothing calls the network per row.
- **Priority:** `articles/priority.py` holds the badge rules and the bonus, as pure functions. The bonus is stored on `Article.signal_bonus`: set when the pipeline creates or updates an article, and corrected by an hourly sweep (`refresh_bonuses`), so a CVE added to KEV next week still lifts last week's article. The inbox shows `score + signal_bonus` and can sort by it.
- **Cross-source grouping:** `articles/grouping.py`, read-time only, for the 50 items on the page. It compares `canonical_url_hash` and `identifiers`, both stored since v2.0. Nothing is hidden or merged, and existing rows are not migrated.
- **Collection feeds:** `FeedLink` gains scope `collection` and a `collection` FK. The URL is the same `/f/<token>/rss.xml`, so token hashing, log redaction and headers are unchanged. The feeds app listens to the library's `collection_leaving` signal and revokes the links of a collection that leaves its workspace.

**Tech Stack:** The M6 stack. No new dependency: JSON comes from the standard library, request pacing uses `threading` and `time.monotonic`. `nvdlib` and `cisa-kev` were only **read**, for field names (ruling 5); they are not installed.

**Spec:** `docs/V2_DESIGN.md`:
- §3.3 (`Article.identifiers`, `canonical_url`; `FeedLink` scope "later one collection");
- §3.4 (pipeline, flood guard, retention);
- §3.5 ("Keep every item", the typical KEV subscription; weights as groundwork for priority);
- §3.6 (adapter interface; items 3 and 4 of the delivery order; 7-day first poll; affected products and severity in the matchable text);
- §3.8 (feed links; "later: a feed link per collection, to share a collection with a partner");
- §3.9 (collection transfer and deletion; owner-only management);
- §3.11 (feature switches: only `rss` on by default; article identity for cross-source grouping);
- §4 (the inbox sketch with the `(KEV)` chip);
- §6 (token leakage, hostile content, privacy data map);
- §10 row M7;
- §12 (recorded responses only, no network in CI);
- §14 (KEV feed address and NVD limits not verified);
- §15 rulings 5 and 6. The brief cited "§16"; the design has no §16, and these rulings are in §15.

**Carried in from M6:** none recorded here. Check the build ledger before Task 1.

## Facts and where they were confirmed (ruling 5)

The official documentation (cisa.gov, nvd.nist.gov) cannot be reached from the build container. Field names were read from packages downloaded with `pip download --no-deps --only-binary=:all:`. Their code was read and never run.

| Fact | Confirmed from | Status |
|---|---|---|
| KEV feed URL `https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json` | `cisa-kev` 2.0.2, `cisa_kev/client.py` (`DOWNLOAD_URL`) | confirmed (library) |
| KEV top level `catalogVersion`, `dateReleased` (ISO date-time), `vulnerabilities[]` | `cisa-kev` 2.0.2, `cisa_kev/client.py` (catalog parser) | confirmed (library) |
| KEV top-level `count`, `title` | — | **confirm at build** (not used) |
| KEV entry `cveID`, `vendorProject`, `product`, `vulnerabilityName`, `shortDescription`, `requiredAction`, `notes` | `cisa-kev` 2.0.2, `cisa_kev/client.py` (`parse_vulnerability`) | confirmed (library) |
| KEV `dateAdded`, `dueDate` as `YYYY-MM-DD` | same (`date.fromisoformat`) | confirmed (library) |
| KEV `knownRansomwareCampaignUse` == `"Known"` means yes | same (`== 'Known'`) | confirmed (library); other values **confirm at build** |
| KEV conditional requests (ETag / Last-Modified) | — | **confirm at build**; the adapter works without them |
| NVD URL `https://services.nvd.nist.gov/rest/json/cves/2.0` | `nvdlib` 0.9.0, `nvdlib/get.py` | confirmed (library) |
| NVD `totalResults`, `resultsPerPage`, `startIndex`, `vulnerabilities[].cve` | `nvdlib` 0.9.0, `nvdlib/get.py`, `nvdlib/cve.py` | confirmed (library) |
| NVD parameters `lastModStartDate`, `lastModEndDate`, `resultsPerPage`, `startIndex`, `cvssV3Severity` (LOW, MEDIUM, HIGH, CRITICAL) | `nvdlib` 0.9.0, `nvdlib/cve.py` | confirmed (library) |
| NVD date format: `datetime.isoformat()` with `+` sent as `%2B` | `nvdlib` 0.9.0, `nvdlib/cve.py` | confirmed (library); whether NVD also accepts `Z` is not checked |
| Date windows of at most 120 days | `nvdlib` 0.9.0, `nvdlib/cve.py` docstring only (nvdlib does not enforce it) | **confirm at build** |
| At most 2,000 results per page | `nvdlib` 0.9.0, `nvdlib/cve.py` (`limit` check 1–2000) | confirmed (library) |
| About 6 s between requests without a key; at least 0.6 s with one | `nvdlib` 0.9.0, `nvdlib/get.py` (default `delay = 6`) and `nvdlib/cve.py` (0.6 s minimum with a key) | confirmed (library) |
| API key sent in header `apiKey` | `nvdlib` 0.9.0, `nvdlib/cve.py` | confirmed (library) |
| A rate-limited request answers **403**; error text in a `message` response header | `nvdlib` 0.9.0, `nvdlib/get.py` (retries on 403; reads `headers['message']`) | confirmed (library); 429 and 503 handling is our own caution |
| CVE `id`, `published`, `lastModified`, `vulnStatus`, `descriptions`, `metrics`, `configurations` | `nvdlib` 0.9.0, `nvdlib/classes.py` (CVE docstring) | confirmed (library) |
| `metrics.cvssMetricV40/V31/V30/V2[]`; `cvssData.baseScore`; `cvssData.baseSeverity` (V4.0, V3.1, V3.0); V2 `baseSeverity` on the metric itself; entry `type == "Primary"` | `nvdlib` 0.9.0, `nvdlib/classes.py` (`_cvss_primary`, `getvars`) | confirmed (library) |
| `configurations[].nodes[].cpeMatch[]` | `nvdlib` 0.9.0, `nvdlib/classes.py` (`getvars`) | confirmed (library) |
| `cpeMatch[].criteria` (CPE 2.3 name) and `cpeMatch[].vulnerable` inside a CVE record | `criteria` appears only in the cpematch API class of `nvdlib/classes.py` | **confirm at build** |
| `descriptions[].lang` == `"en"` and `descriptions[].value` | — | **confirm at build** |
| `vulnStatus` value `"Rejected"` | — (`nvdlib` mentions a "CVE Rejected" history event and the `noRejected` parameter) | **confirm at build** |
| Time zone of `published` / `lastModified` (no offset is assumed to mean UTC) | — | **confirm at build** |
| CVE detail link `https://nvd.nist.gov/vuln/detail/<CVE id>` | `nvdlib` 0.9.0, `nvdlib/classes.py` (`self.url`) | confirmed (library) |
| Size of a 500-result NVD page (must stay under the 10 MB client cap) | — | **confirm at build** |

**Verification of everything marked "confirm at build":** Task 11 extends `.github/workflows/live-check.yml` (GitHub Actions can reach the internet, ruling 5). With `--live`, `check_adapters` **fails** when a live fetch skips any record as unreadable, returns no items, returns no facts (KEV: an empty catalog), or a page is over the size cap. A wrong field name or date format therefore turns the workflow red. Until the first green run, the adapter docs say "not verified against the live service".

## Global Constraints

- **Earlier milestones:** everything in the M1–M6 Global Constraints still binds:
  - settings only from the environment;
  - ORM only;
  - strict CSP: no inline scripts or styles in app pages;
  - every user-facing string translated;
  - tests on SQLite, MariaDB and PostgreSQL through `/tmp/claude-0/s/423768564341/scratchpad/run-v2-tests.sh`;
  - tests never depend on database text ordering;
  - no outside network in tests;
  - v1 files (`app/`, root `Dockerfile`, root compose, `requirements*.txt`, `config.yaml`) never modified.
- **Readability standard (maintainer, binding, verbatim):** "I need the code to be very much readable so that we can easily skim when need be. Don't use complex long lines that are efficient but not readable, and duplicates. I need a clean code, well organized, so that whenever we decided to add/remove stuffs it's easy and efficient." In practice:
  - short functions with one job and plain names;
  - one helper in one place:
    - one badge rule (`priority.signals_for`) and one bonus rule (`priority.bonus_for`), used by the pipeline, the sweep and the pages;
    - one facts store (`articles/vulnerabilities.py`);
    - one feed-response helper for both scopes;
    - `feed_url(token)` lives in `feeds/services.py` and is used by both settings pages, never copied;
  - adapter HTTP helpers stay in `adapters/common.py`, so no adapter imports another;
  - thin views; comments say why.
  - Reviewers treat violations as Important.
- **Network:**
  - every fetch goes through `SafeHttpClient`; adapters never build their own client;
  - tests use fixture files under `rssphaser/sources/tests/fixtures/` and a `FakeHttp` like `test_github_advisories.py`.
  - The fixtures are **hand-built** in the shape confirmed above (the services cannot be reached to record them). Each fixture file starts with a `_comment` key saying so. Replacing them with trimmed real responses after the first green live check is a maintainer step (End of M7).
- **Feature switches (§3.11):** `InstanceSettings.adapter_cisa_kev_enabled` and `adapter_nvd_enabled`, both default **off**. The existing `adapter_<kind>_enabled` pattern makes `enabled_adapters()` and the scheduler respect them with no other change.
  - Badges and grouping have no switch of their own: they show only when facts exist.
  - Collection feeds follow `collections_enabled`.
- **Secrets:** `NVD_API_KEY` (optional, also `NVD_API_KEY_FILE`) is read with `env.secret`, like `GITHUB_TOKEN`.
  - It is sent only in the `apiKey` header, only to `services.nvd.nist.gov`.
  - It is dropped on a redirect to another origin: Task 6 adds `apiKey` to `http._CREDENTIAL_HEADERS`.
  - It never appears in an error, a log line, `last_error` or a page.
- **No names in the audit log (M5 ruling):** collection feed links are audited with targets `feed_link:<pk>` and detail `{"collection": <pk>}`. Never the label or the collection name.
- **Times:** the database stores UTC. Every function that depends on the clock takes `now: datetime | None = None` (or an injected `clock`, like the GitHub adapter).
- **Content rules for collection feeds (same as digests, §3.10):** title, `safe_link` link, source label, date, and the client note as plain text.
  - Never comments, never upstream HTML: a partner is a third party, and publishers' terms may restrict redistribution.

## Review Focus

1. **NVD rate limiting:**
   - NVD answers 403 when rate-limited (confirmed in `nvdlib`); what an invalid or revoked `NVD_API_KEY` returns is **confirm at build**;
   - several NVD sources share one rate limit.

   Expected:
   - every NVD request from every NVD source goes through one process-wide pacer: 6 s apart without a key, 1 s apart with one;
   - 403, 429 and 503 end the poll as an error with `retry_after_seconds` (Retry-After, else 600);
   - the cursor does not move, so the window is fetched again;
   - the error text never contains the key.

   Tests: Task 6 `test_rate_limit_answer_is_an_error_with_a_wait_and_keeps_the_cursor`, `test_two_sources_share_one_pacer`, `test_key_never_in_error_text`, and `test_http.py::test_api_key_header_dropped_on_cross_origin_redirect`.
2. **The KEV catalog is republished with the same items, or arrives truncated.** Expected:
   - an identical catalog rewrites no article and marks nothing "updated": `extra` holds only per-entry fields, never `catalogVersion` or `dateReleased`;
   - an empty or truncated catalog never wipes the badges: one poll removes at most `MAX_KEV_REMOVALS_PER_POLL = 25` entries; beyond that, removals are held and the source shows why.

   Tests: Task 3 `test_republished_catalog_changes_nothing`, Task 1 `test_large_kev_shrink_holds_removals`.
3. **One CVE in many articles, or one article with many CVEs** (a Patch Tuesday roundup). Expected:
   - grouping uses identifiers only for articles with at most `MAX_GROUPING_IDENTIFIERS = 3`, so a roundup does not "also report" everything;
   - the count is distinct **sources** in this workspace's inbox, never articles, never other workspaces;
   - the hourly sweep touches only articles whose bonus changes.

   Tests: Task 8 `test_roundup_identifiers_do_not_group`, `test_other_workspaces_never_counted`; Task 2 `test_sweep_updates_only_changed_bonuses`.
4. **Very long product lists in NVD records** (thousands of CPE matches). Expected:
   - affected products are reduced to distinct `vendor product` pairs, sorted, at most `MAX_PRODUCTS = 25`, then "and N more";
   - the text stays under the RSS adapter's `MAX_TEXT_LENGTH`;
   - a page over the 10 MB client cap fails as an error, not a crash.

   Tests: Task 5 `test_product_list_is_deduplicated_and_capped`, Task 6 `test_oversized_page_is_an_error`.
5. **A collection feed token leaks, or outlives the reason it was given.** Expected:
   - tokens are hashed, shown once, redacted from logs (same `/f/<token>/` path), and served with `Referrer-Policy: no-referrer` and `Cache-Control: private, max-age=0`;
   - the link stops working when it is revoked, when its creator stops being an owner or admin of the collection's workspace, when the collection is transferred or deleted, or when collections are switched off;
   - every collection owner sees and can revoke every link of that collection.

   Tests: Task 9 `test_collection_link_stops_when_creator_loses_ownership`, `test_transfer_revokes_collection_links`; Task 10 `test_any_owner_sees_and_revokes_collection_links`.

---

### Task 1: Feature switches, vulnerability facts and their store

**Files:**
- Create:
  - `rssphaser/articles/vulnerabilities.py`;
  - `rssphaser/articles/migrations/0003_vulnerability_info.py`;
  - `rssphaser/core/migrations/0011_vulnerability_adapter_switches.py`;
  - tests `rssphaser/articles/tests/test_vulnerabilities.py`.
- Modify:
  - `rssphaser/articles/models.py`;
  - `rssphaser/articles/admin.py` (read-only `VulnerabilityInfo` list for administrators; create the file if it is missing);
  - `rssphaser/sources/adapters/base.py`;
  - `rssphaser/core/models.py`;
  - `rssphaser/core/admin.py` (both switches in the "Features" group, after `adapter_github_advisories_enabled`).

**Interfaces — Produces:**
- **`InstanceSettings`** new fields: `adapter_cisa_kev_enabled` (False), `adapter_nvd_enabled` (False).
- **`base.py`:**
  - `SEVERITIES = ("low", "medium", "high", "critical")`, ordered lowest first.
  - `@dataclass(frozen=True) SeverityFact(identifier: str, origin: str, severity: str, score: Decimal | None = None)`. `origin` is `"nvd"` or `"github"`; `severity` is one of `SEVERITIES`.
  - `@dataclass(frozen=True) KevFact(cve_id: str, added_on: date, ransomware: bool)`.
  - `FetchResult` gains:
    - `severity_facts: list[SeverityFact] = field(default_factory=list)`;
    - `kev_catalog: list[KevFact] | None = None`: the **whole** catalog, only from `cisa_kev`; None means "no catalog in this result".
- **`VulnerabilityInfo`** (in `articles/models.py`):
  - `identifier` (`ExactCharField(max_length=64)`, unique): a CVE id (`CVE-…`, upper case) or a GHSA id (`GHSA-…`, lower-case tail), as `extract_identifiers` normalizes them;
  - `kev_added_on` (`DateField`, null): set means "in the KEV catalog";
  - `kev_ransomware` (False);
  - `nvd_severity` (8 characters, choices `SEVERITIES`, blank allowed);
  - `nvd_score` (`DecimalField(max_digits=3, decimal_places=1)`, null);
  - `github_severity` (8 characters, choices, blank allowed);
  - `updated_at` (`auto_now`).
  - Properties: `in_kev -> bool`; `severity -> str`, which is `nvd_severity or github_severity`. NVD is preferred: it scores the CVE itself, GitHub scores one package advisory.
- **`vulnerabilities.py`:**
  - `MAX_KEV_REMOVALS_PER_POLL = 25`.
  - `@dataclass(frozen=True) KevUpdate(added: int, removed: int, held_removals: int)`.
  - `record_severities(facts: list[SeverityFact]) -> int`:
    - upserts each identifier, writing only the origin's own columns (`nvd_*` or `github_severity`);
    - ignores severities outside `SEVERITIES` (GitHub may send `"unknown"`);
    - one bulk read, then `bulk_create` and `bulk_update`, in batches of 500;
    - returns the number of rows changed.
  - `replace_kev_catalog(entries: list[KevFact]) -> KevUpdate`:
    - sets `kev_added_on` and `kev_ransomware` for every entry;
    - clears them for identifiers no longer listed, **unless** that would clear more than `MAX_KEV_REMOVALS_PER_POLL`. Then nothing is cleared and `held_removals` says how many were kept.
  - `facts_for(identifiers: Iterable[str]) -> dict[str, VulnerabilityInfo]`: one query, batched by 500 identifiers.

- [ ] **Step 1: Failing tests:**
  - `test_switches_default_off_and_hide_the_kinds`: `enabled_adapters()` lacks `cisa_kev` and `nvd` until switched on; `rss` stays on;
  - `test_record_severities_writes_only_the_origin_columns` (a GitHub fact never overwrites `nvd_severity`);
  - `test_severity_prefers_nvd_over_github`;
  - `test_unknown_severity_ignored`;
  - `test_replace_kev_catalog_adds_and_removes`;
  - `test_large_kev_shrink_holds_removals`: 30 stored entries, an empty catalog, so `held_removals == 30` and the badges stay;
  - `test_facts_for_reads_in_batches` (1,200 identifiers, at most 3 queries).
- [ ] **Step 2–4:** Run → FAIL. Implement. Run → PASS. Then run `makemigrations --check`, `run-v2-tests.sh` and ruff.
- [ ] **Step 5: Commit** `Add the vulnerability facts table and the KEV and NVD switches`.

### Task 2: Priority: badges, bonus, pipeline and hourly sweep; GitHub severities

**Files:**
- Create:
  - `rssphaser/articles/priority.py`;
  - `rssphaser/articles/migrations/0004_article_signal_bonus.py` (AddField only);
  - `rssphaser/articles/migrations/0005_backfill_github_severities.py` (RunPython only, atomic, reverse = no-op);
  - tests `rssphaser/articles/tests/test_priority.py`.
- Modify:
  - `rssphaser/articles/models.py`;
  - `rssphaser/sources/pipeline.py`;
  - `rssphaser/sources/adapters/github_advisories.py`;
  - `rssphaser/sources/management/commands/run_scheduler.py`;
  - tests `test_pipeline.py`, `test_github_advisories.py`, `test_scheduler.py`.

**Interfaces — Consumes:** Task 1. **Produces:**
- `Article.signal_bonus` (`PositiveSmallIntegerField`, default 0).
- **`priority.py`:**
  - Constants, documented in the user guide:
    - `KEV_BONUS = 10`;
    - `SEVERITY_BONUS = {"critical": 5, "high": 3, "medium": 1, "low": 0}`;
    - `REFRESH_WINDOW = timedelta(days=90)`: the inbox retention default;
    - `REFRESH_BATCH = 1000`.

    Keyword weights default to 1, so a KEV article ranks above any ordinary match.
  - `@dataclass(frozen=True) Signals(actively_exploited: bool = False, ransomware: bool = False, kev_added_on: date | None = None, severity: str = "")`.
  - `signals_for(identifiers, facts: dict[str, VulnerabilityInfo]) -> Signals`:
    - actively exploited when **any** identifier is in KEV (`kev_added_on` is the earliest);
    - severity = the highest of the identifiers' severities.
  - `bonus_for(signals: Signals) -> int`: `KEV_BONUS` when actively exploited, plus `SEVERITY_BONUS.get(signals.severity, 0)`.
  - `bonuses_for(identifier_lists: dict[K, list[str]]) -> dict[K, int]`: one `facts_for` call for all of them. The pipeline uses it per dedup id, the sweep per article id.
  - `refresh_bonuses(*, now=None) -> int`:
    - reads `(pk, identifiers, signal_bonus)` of articles with `fetched_at >= now - REFRESH_WINDOW`, in batches of `REFRESH_BATCH` ordered by pk;
    - recomputes each batch with `bonuses_for`;
    - `bulk_update`s only the rows whose bonus changed;
    - returns how many changed.
- **Pipeline** (inside the poll's transaction):
  - `_record_facts(result) -> str` runs in `_store_result` after `_remember_state` and **before** `_store_items`, so a KEV item's own fact counts when it matches:
    - it calls `record_severities(result.severity_facts)`;
    - when `result.kev_catalog is not None`, it calls `replace_kev_catalog`;
    - it returns a note for `last_error`, joined with `_skipped_items_error` by `"; "` (e.g. `"KEV catalog shrank by 40 entries; removals held"`).
  - The facts are stored for every record fetched, matched or not: the facts are instance-wide, the items are per subscription.
  - `_new_article` and `_update_changed_articles` set `signal_bonus` from one `bonuses_for` call over the poll's items. `"signal_bonus"` joins the `bulk_update` field list, not `ARTICLE_CONTENT_FIELDS`: a changed bonus alone does not mark an article "updated".
- **GitHub adapter:** `fetch` also returns `severity_facts`: one `SeverityFact(origin="github")` for the GHSA id and one for the `cve_id` when present, from every advisory it read. A helper `_severity_facts(advisories)` sits next to `_readable_items`. The score is `cvss.score` when present.
- **Migration 0005:**
  - reads articles whose `source.kind == "github_advisories"`, with `.iterator(chunk_size=500)`;
  - writes `github_severity` for each identifier from `extra["severity"]` when it is one of the four values.

  It is a plain data copy, so the existing advisories show their severity badge at once. The first sweep sets their bonuses.
- **Scheduler:** job `priority` (interval 3600 s, default executor, `with_fresh_connections`, `JOB_OPTIONS`). It is guarded by `runner.holds_lease`, like `run_retention`, and calls `refresh_bonuses()`.

- [ ] **Step 1: Failing tests:**
  - `test_signals_take_kev_from_any_identifier_and_the_highest_severity`;
  - `test_bonus_values` (a table over the KEV and severity combinations);
  - `test_poll_stores_facts_for_unmatched_records_too`;
  - `test_new_article_gets_its_bonus_at_match_time`;
  - `test_bonus_change_alone_does_not_mark_updated`;
  - `test_sweep_updates_only_changed_bonuses` (it asserts the number of rows updated);
  - `test_sweep_lifts_an_article_after_its_cve_joins_kev`;
  - `test_github_advisory_reports_severity_for_ghsa_and_cve`;
  - `test_backfill_copies_stored_github_severities` (a migration test, like `library/tests/test_migrations.py`);
  - `test_scheduler_registers_the_priority_job`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Rank articles by exploitation and severity`.

### Task 3: The `cisa_kev` adapter

**Files:**
- Create:
  - `rssphaser/sources/adapters/cisa_kev.py`;
  - fixtures `rssphaser/sources/tests/fixtures/kev_catalog.json` (6 entries: 2 added in the last 7 days relative to the test clock, 1 with `knownRansomwareCampaignUse: "Known"`, 1 with an empty `notes`, 1 missing `cveID`, 1 older than 30 days) and `kev_not_a_catalog.json`;
  - tests `rssphaser/sources/tests/test_cisa_kev.py`.
- Modify: `rssphaser/sources/adapters/__init__.py` (one `register_adapter(CisaKevAdapter())` line); `rssphaser/sources/adapters/common.py` (`NVD_DETAIL_URL`).

**Interfaces — Consumes:** Task 1. **Produces:**
- Constants:
  - `KEV_URL` (table above);
  - `NVD_DETAIL_URL = "https://nvd.nist.gov/vuln/detail/"`, defined in `adapters/common.py` (Task 5 uses it too): KEV entries have no page of their own;
  - `FIRST_POLL_LOOKBACK = timedelta(days=7)`;
  - `ITEM_WINDOW = timedelta(days=30)`;
  - `AUTHOR = "CISA KEV catalog"`.
- `CisaKevConfigForm(forms.Form)`: no fields. There is one catalog, so every subscription shares one `Source` (`fetch_key("cisa_kev", {})`).
- `CisaKevAdapter(SourceAdapter)`:
  - `kind = "cisa_kev"`, `label = "CISA Known Exploited Vulnerabilities"`;
  - `minimum_interval_minutes = 60`;
  - `sample_config = {}`;
  - `polled_without_subscription = True` (Task 4);
  - `__init__(self, clock=lambda: datetime.now(UTC))`;
  - `canonical_config(raw) -> {}`; `display_url(config) -> KEV_URL`.
- `fetch(source, http) -> FetchResult`:
  - a conditional GET with `source.etag` / `source.last_modified`; 304 gives `"not_modified"`, which leaves the facts alone;
  - errors use `ERROR_STATUS_START` and `retry_after_seconds` from `common.py`;
  - a body that is not an object with a `vulnerabilities` list gives `"error"` and `"KEV sent a response that is not a catalog"`.
  - On success:
    - `kev_catalog` = every readable entry;
    - `items` = the entries with `dateAdded >= since`, where `since = max(cursor["since"], today - ITEM_WINDOW)`, so a long-running source does not re-send years of entries;
    - a missing cursor means `today - FIRST_POLL_LOOKBACK`, which is stored as `state["since"]` (ISO date). `subscriptions._fetch_everything_now` clears the cursor, so a new subscriber gets the last 7 days;
    - `skipped_items` = entries missing a needed field.
  - The state carries the `etag` and `last_modified` validators too.
- `normalize_entry(entry: dict) -> NormalizedItem`:
  - `dedup_id = cveID`;
  - `title = f"{cveID}: {vulnerabilityName}"`;
  - `link = safe_link(NVD_DETAIL_URL + cveID)`;
  - `published` = `dateAdded` at 00:00 UTC;
  - `author = AUTHOR`;
  - `identifiers = extract_identifiers(cveID)`;
  - `text`: one line per paragraph, empty ones left out:
    - `shortDescription`;
    - `"Actively exploited: in the CISA KEV catalog since <dateAdded>"`;
    - `"Affected: <vendorProject> <product>"`;
    - `"Required action: <requiredAction>"`;
    - `"Due date: <dueDate>"`;
    - `"Known ransomware campaign use: yes"` when `"Known"`;
    - `notes`.
  - `html` = those paragraphs escaped, then `sanitize_html`, like `github_advisories._paragraphs`;
  - `extra = {"kev_added_on", "kev_due_on", "ransomware": bool, "vendor", "product"}`: per-entry fields only (Review Focus 2).
- `kev_fact(entry) -> KevFact`.

- [ ] **Step 1: Failing tests:**
  - `test_adapter_is_registered_with_its_metadata`;
  - `test_config_is_empty_and_shared`;
  - `test_first_poll_returns_the_last_7_days_and_the_whole_catalog`;
  - `test_later_poll_window_is_capped_at_30_days`;
  - `test_entry_mapping` (title, link, text lines, identifiers, extra);
  - `test_ransomware_flag_only_for_known`;
  - `test_unreadable_entry_is_counted_not_fatal`;
  - `test_not_modified_keeps_facts`;
  - `test_not_a_catalog_is_an_error`;
  - `test_republished_catalog_changes_nothing`: two polls through `poll_source` with the same body; the second updates no article and creates no inbox item;
  - `test_keep_every_item_subscription_files_new_entries` (§3.5).
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Add the CISA KEV catalog as a source type`.

### Task 4: Poll the KEV catalog for the whole instance

Badges must not depend on whether some workspace happens to subscribe to KEV ("regardless of which source reported it").

**Files:**
- Modify:
  - `rssphaser/sources/adapters/base.py` (`polled_without_subscription: bool = False`);
  - `rssphaser/sources/adapters/__init__.py` (`instance_wide_kinds() -> set[str]`: enabled kinds whose adapter sets the flag);
  - `rssphaser/sources/services.py`;
  - `rssphaser/sources/scheduler.py`;
  - `rssphaser/sources/retention.py` (keep a source with no subscription when its kind is instance-wide; check the existing orphan-source rule and extend it there only).
- Tests: `test_scheduler.py`, `test_sources.py`.

**Interfaces — Produces:**
- `services.ensure_instance_wide_sources() -> int`: for each kind in `instance_wide_kinds()`, `_get_or_create_source(adapter, adapter.canonical_config(adapter.sample_config))`. Returns how many were created.
- `Runner.tick` calls it once per tick while holding the lease, before `_due_source_ids`: one cheap query per kind.
- `_due_source_ids`: due **and** (`has_enabled_subscription` **or** `kind__in=instance_wide_kinds()`).
- With no subscription, a poll still stores facts and recent items. It files nothing, because there is no subscription to file into.

- [ ] **Step 1: Failing tests:**
  - `test_kev_source_created_and_polled_without_subscriptions_when_switched_on`;
  - `test_nothing_created_or_polled_while_switched_off`;
  - `test_rss_source_without_subscription_still_not_polled`;
  - `test_instance_wide_source_survives_retention`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Keep the KEV catalog current for every workspace`.

### Task 5: NVD records → items and facts

Pure functions with no HTTP, so the long-list and severity rules are tested on their own.

**Files:**
- Create:
  - `rssphaser/sources/adapters/nvd_records.py`;
  - fixtures `nvd_page1.json` (3 CVEs: one with V3.1 Primary and Secondary metrics, one with only V4.0, one with only V2), `nvd_many_products.json` (1 CVE with 300 CPE matches across 40 products), `nvd_rejected.json`;
  - tests `rssphaser/sources/tests/test_nvd_records.py`.

**Interfaces — Produces:**
- Constants:
  - `NVD_DETAIL_URL`, imported from `adapters/common.py` (Task 3);
  - `MAX_PRODUCTS = 25`;
  - `TITLE_DESCRIPTION_LENGTH = 160`;
  - `METRIC_PREFERENCE = ("cvssMetricV31", "cvssMetricV30", "cvssMetricV40", "cvssMetricV2")`: version 3 first, because GitHub and most readers quote it;
  - `REJECTED_STATUS = "Rejected"` (**confirm at build**);
  - `AUTHOR = "National Vulnerability Database"`.
- `@dataclass(frozen=True) CvssRating(version: str, score: Decimal, severity: str)`.
- `cvss_rating(metrics: dict) -> CvssRating | None`:
  - the first version in `METRIC_PREFERENCE` that has entries;
  - within it, the entry with `type == "Primary"`, else the first;
  - `baseScore` and `baseSeverity` are read from `cvssData` (from the metric for V2);
  - the severity is lower-cased, and a severity outside `SEVERITIES` (e.g. `NONE`) gives None.
- `affected_products(configurations: list) -> list[str]`:
  - distinct `"vendor product"` pairs from `cpeMatch[].criteria` (CPE 2.3 fields 3 and 4; `_` shown as a space);
  - only matches with `vulnerable` true, or all when the key is absent (**confirm at build**);
  - sorted; at most `MAX_PRODUCTS`, then one line `"and N more"`.
- `english_description(descriptions: list) -> str`: `lang == "en"`, else the first `value`, else `""`.
- `normalize_cve(record: dict) -> NormalizedItem`, where `record` is `vulnerabilities[i]["cve"]`:
  - `dedup_id = id`;
  - `title = f"{id}: {description cut at TITLE_DESCRIPTION_LENGTH on a word, with '…'}"`;
  - `link = safe_link(NVD_DETAIL_URL + id)`;
  - `published` from `published`, read as UTC when it has no offset;
  - `text` lines: the description, `"Severity: high (CVSS 3.1 score 7.5)"` when rated, one `"Affected: …"` line per product. Cut to `MAX_TEXT_LENGTH` from `rss.py`; move that constant to `common.py` rather than importing `rss`;
  - `html` = the escaped paragraphs, sanitized;
  - `identifiers = extract_identifiers(id)`;
  - `extra = {"severity", "cvss_score" (str), "cvss_version", "last_modified", "withdrawn": vulnStatus == REJECTED_STATUS}`.
- `severity_fact(record: dict) -> SeverityFact | None` (`origin="nvd"`).

- [ ] **Step 1: Failing tests:**
  - `test_rating_prefers_v31_primary`;
  - `test_rating_falls_back_to_v40_then_v2`;
  - `test_rating_none_without_metrics_or_with_severity_none`;
  - `test_product_list_is_deduplicated_and_capped`;
  - `test_non_vulnerable_matches_left_out`;
  - `test_english_description_chosen`;
  - `test_item_mapping_puts_products_and_severity_in_text`;
  - `test_rejected_cve_marked_withdrawn`;
  - `test_published_without_offset_is_utc`;
  - `test_title_is_cut_on_a_word`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Read NVD CVE records into items and severities`.

### Task 6: The `nvd` adapter: windows, paging, pacing, key

**Files:**
- Create:
  - `rssphaser/sources/adapters/nvd.py`;
  - fixtures `nvd_window_page1.json` and `nvd_window_page2.json` (`totalResults: 3`, `resultsPerPage: 2`), `nvd_total_changed.json` (`totalResults: 2` on page 2), `nvd_too_many.json` (`totalResults: 6000`);
  - tests `rssphaser/sources/tests/test_nvd.py`.
- Modify:
  - `rssphaser/sources/adapters/__init__.py` (register);
  - `rssphaser/sources/http.py` (`_CREDENTIAL_HEADERS` gains `"apiKey"`; HTTPHeaderDict is case-insensitive);
  - `rssphaser/settings.py` (`NVD_API_KEY = env.secret("NVD_API_KEY", "")`, beside `GITHUB_TOKEN`, with the same comment style);
  - `.env.v2.example` (`#NVD_API_KEY=`, with "Also read from NVD_API_KEY_FILE"; `test_config_reference` enforces this);
  - `test_http.py`.

**Interfaces — Consumes:** Task 5. **Produces:**
- Constants:
  - `API_URL`;
  - `PAGE_SIZE = 500`: well below the 2,000 maximum so a page stays under the 10 MB client cap (**confirm at build**);
  - `MAX_RESULTS_PER_POLL = 5000`;
  - `MAX_WINDOW = timedelta(days=120)`;
  - `MIN_WINDOW = timedelta(hours=1)`;
  - `FIRST_POLL_LOOKBACK = timedelta(days=7)`;
  - `DELAY_WITHOUT_KEY = 6.0`, `DELAY_WITH_KEY = 1.0`;
  - `RATE_LIMIT_STATUSES = (403, 429, 503)`, `RATE_LIMIT_WAIT_SECONDS = 600`.
- `NvdConfigForm`: `severity` (`""`, `low`, `medium`, `high`, `critical`; optional). Canonical form `{}` or `{"severity": "high"}`, sent as `cvssV3Severity=HIGH`. The user guide says this filter leaves out CVEs rated only with CVSS 4.0 or 2.
- `class RequestPacer`:
  - `__init__(self, sleep=time.sleep, clock=time.monotonic)`;
  - a context manager `turn(self, delay: float)`: takes a `threading.Lock`, sleeps until `delay` seconds after the end of the previous request, yields, then records the end time.
  - Module-level `NVD_PACER = RequestPacer()` is shared by every NVD source in the scheduler process. There is only one: it holds the lease.
- `NvdAdapter`:
  - `kind = "nvd"`, `label = "NVD CVE API"`;
  - `minimum_interval_minutes = 60`;
  - `sample_config = {"severity": "critical"}`;
  - `__init__(self, clock=…, pacer=NVD_PACER)`.
- **Cursor** `{"window_start": iso}`. Missing or unreadable means `now - FIRST_POLL_LOOKBACK`.
- `fetch`:
  1. `window_end = min(now, window_start + MAX_WINDOW)`.
  2. GET page 0 with `lastModStartDate`, `lastModEndDate` (`isoformat(timespec="seconds")` of aware UTC), `resultsPerPage=PAGE_SIZE`, `startIndex=0` and the optional `cvssV3Severity`.
     - Header `apiKey` only when `settings.NVD_API_KEY` is set.
     - Each request goes inside `pacer.turn(DELAY_WITH_KEY if key else DELAY_WITHOUT_KEY)`.
  3. When `totalResults > MAX_RESULTS_PER_POLL` and the window is longer than `MIN_WINDOW`, halve the window and start again. At `MIN_WINDOW` the window is not split further and every page of it is fetched, whatever the cap: a one-hour bulk re-analysis at NVD is rare, and skipping records would lose them.
  4. Fetch the remaining pages, `startIndex += resultsPerPage`.
  5. If any page reports a different `totalResults` than page 0, the set shifted while paging: a CVE modified again leaves the window and moves the indexes. The result keeps the items but keeps `window_start` unchanged, so the same window is read again next poll. The pipeline deduplicates the repeats.
  6. Otherwise, the new state is `{"window_start": window_end}`.
- Items come from `normalize_cve`; facts from `severity_fact` for every readable record; unreadable records are counted in `skipped_items`.
- **Errors** (the cursor never moves on an error):
  - a status in `RATE_LIMIT_STATUSES` gives `"NVD rate limit or refusal (HTTP <status>)"` with `retry_after_seconds(result) or RATE_LIMIT_WAIT_SECONDS`;
  - other HTTP errors use `retry_after_seconds`;
  - a body that is not a CVE page (no `vulnerabilities` list, no integer `totalResults`) gives `"NVD sent a response that is not a CVE page"`;
  - `ResponseTooLargeError` and other `FetchError`s become `"error"`.
- The key is never formatted into any message.

- [ ] **Step 1: Failing tests:**
  - `test_adapter_is_registered_with_its_metadata`;
  - `test_first_poll_asks_for_the_last_7_days`;
  - `test_window_never_longer_than_120_days` (cursor 200 days old);
  - `test_two_pages_followed_and_cursor_advances_to_window_end`;
  - `test_window_retried_when_total_changes_mid_window`;
  - `test_large_window_is_halved`;
  - `test_severity_filter_sent_upper_case`;
  - `test_key_header_only_when_set`;
  - `test_key_never_in_error_text`;
  - `test_rate_limit_answer_is_an_error_with_a_wait_and_keeps_the_cursor` (403, and 429 with `Retry-After: 120`);
  - `test_two_sources_share_one_pacer` (a fake clock and sleep: the second request waits 6 s);
  - `test_oversized_page_is_an_error`;
  - `test_not_a_cve_page_is_an_error`;
  - `test_http.py::test_api_key_header_dropped_on_cross_origin_redirect`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Add the NVD CVE API as a source type`.

### Task 7: Inbox badges and priority order

**Files:**
- Modify:
  - `rssphaser/articles/services.py`, `forms.py`, `views.py`;
  - templates `articles/_item.html`, `articles/_preview.html`;
  - `rssphaser/static/css/` (the component sheet the inbox uses: badge variants `kev` and `severity-<level>`, no inline styles);
  - tests `test_inbox.py`.

**Interfaces — Consumes:** Task 2. **Produces:**
- `services.with_signals(items: list[InboxItem]) -> list[InboxItem]`: sets `item.signals` (a `Signals`) on each item from one `facts_for` over the page's identifiers. Used by the inbox list, the preview and the htmx single-row answer, so one row never renders differently from the list.
- `InboxFilterForm.order`: a `ChoiceField` with `newest` (default, "Newest first") and `priority` ("Highest priority first").
- `services.by_priority(items) -> QuerySet`: annotates `priority = F("score") + F("article__signal_bonus")`, then orders by `-priority` and the `newest_first` tie-break. `newest_first` stays the default.
- `filter_items` leaves ordering alone; the view applies the order after filtering.
- Templates:
  - `_item.html` shows the score as `item.score|add:item.article.signal_bonus`;
  - it shows an "Actively exploited" badge when `item.signals.actively_exploited` (§4 sketch, `(KEV)`), with title text "In the CISA KEV catalog";
  - it shows a severity badge ("Critical", "High", "Medium", "Low") when `item.signals.severity`;
  - `_preview.html` adds "Added to the CISA KEV catalog on <date>" and "Known ransomware campaign use" when set.
- The inbox constant-query bound rises from 13 by the one facts query, with a comment.

- [ ] **Step 1: Failing tests:**
  - `test_rss_article_mentioning_a_kev_cve_shows_actively_exploited`;
  - `test_severity_badge_from_nvd_or_github`;
  - `test_score_shown_includes_the_bonus`;
  - `test_priority_order_puts_kev_first_then_newest`;
  - `test_htmx_row_keeps_its_badges`;
  - `test_inbox_query_count_stays_constant`, updated.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Show exploitation and severity in the inbox and sort by priority`.

### Task 8: "Also reported by N sources"

**Files:**
- Create: `rssphaser/articles/grouping.py`; tests `rssphaser/articles/tests/test_grouping.py`.
- Modify: `rssphaser/articles/views.py`; templates `_item.html` and `_preview.html`; `test_inbox.py`.

**Interfaces — Produces:**
- Constants:
  - `GROUPING_WINDOW = timedelta(days=30)`;
  - `GROUPING_SCAN_LIMIT = 5000`: the inbox retention default;
  - `MAX_GROUPING_IDENTIFIERS = 3`;
  - `MAX_RELATED_SHOWN = 10`.
- `@dataclass(frozen=True) Related(source_count: int, item_ids: tuple[int, ...])`.
- `grouping_keys(article) -> set[tuple[str, str]]`: `("url", canonical_url_hash)` when it is not empty, plus `("id", identifier)` for each identifier, but only when the article has at most `MAX_GROUPING_IDENTIFIERS` of them.
- `related_items(workspace, page_items, *, now=None) -> dict[int, Related]`:
  - one query over **this workspace's** inbox items with `matched_at >= now - GROUPING_WINDOW`, newest first, capped at `GROUPING_SCAN_LIMIT`;
  - it reads only `pk`, `article__source_id`, `article__canonical_url_hash`, `article__identifiers`;
  - Python builds key → {(source id, item pk)};
  - for each page item: the items sharing a key, minus those from the item's own source. `source_count` = distinct other sources.
  - It is pure grouping over the rows read, so other workspaces and their subscriptions are never counted.
- The view sets `item.related` for the page (`with_signals` and `related_items` together in one `_decorate(page_items, workspace)` helper).
- `_item.html` shows the chip "Also reported by %(count)s source" / "…sources" (`ngettext`) when `source_count > 0`.
- The preview lists up to `MAX_RELATED_SHOWN` related items (title, source label, link to their preview), loaded in one query.
- The query bound rises by one more, with a comment.

- [ ] **Step 1: Failing tests:**
  - `test_same_canonical_url_from_two_sources_groups`;
  - `test_same_cve_from_kev_and_rss_groups`;
  - `test_same_source_never_counts_itself`;
  - `test_roundup_identifiers_do_not_group`;
  - `test_other_workspaces_never_counted`;
  - `test_items_older_than_the_window_ignored`;
  - `test_preview_lists_related_items`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Show when other sources reported the same thing`.

### Task 9: Collection feed links: model, resolution, feed body

**Files:**
- Create: `rssphaser/feeds/migrations/0002_collection_scope.py`; tests `rssphaser/feeds/tests/test_collection_feeds.py`.
- Modify:
  - `rssphaser/feeds/models.py`, `services.py`, `builder.py`, `views.py`;
  - `rssphaser/feeds/apps.py` (connect the receiver, `dispatch_uid="feeds.collection_leaving"`, like `digests/apps.py`);
  - `rssphaser/feeds/views_settings.py` (use `services.feed_url`).

**Interfaces — Produces:**
- **`FeedLink`:**
  - `Scope.COLLECTION = "collection"`;
  - `collection` FK to `library.Collection`, null, CASCADE, `related_name="feed_links"`;
  - `CheckConstraint` `feed_link_scope_matches_collection`: (`scope="inbox"` and `collection` null) or (`scope="collection"` and `collection` not null).
- **`services.py`:**
  - `feed_url(token) -> str`, moved from `views_settings._feed_url`;
  - `create_collection_feed_link(user, collection, label, *, request=None) -> tuple[FeedLink, str]`:
    - the caller has checked owner access;
    - `workspace = collection.workspace`;
    - the same `feed_links` quota (per user) and token generation as `create_feed_link`: extract `_new_token_link(...)` so neither copies the other;
    - audit `FEED_LINK_CREATED`, target `feed_link:<pk>`, detail `{"collection": pk}`;
  - `resolve(token)` keeps its inbox rules. For a collection link it also requires:
    - `collections_enabled`;
    - `link.collection.workspace_id == link.workspace_id`;
    - the creator's membership role in `WorkspaceMember.MANAGER_ROLES`.

    One helper, `_still_valid(link) -> bool`, holds the scope rules.
  - `revoke_collection_links(sender, collection, **kwargs) -> None`: the `collection_leaving` receiver. It revokes every active link of the collection through `revoke(link)`, on transfer and deletion alike.
- **`builder.py`:**
  - `build_collection_rss(collection, *, base_url, title) -> bytes`;
  - items = the collection's live `SavedArticle` rows (`removed_at` null), `-added_at`, `-pk`, capped at `FEED_ITEM_CAP`.
  - Each item:
    - `title`;
    - `link=saved.link`;
    - `description` = the client note (plain text, escaped by the generator; None when empty);
    - `pubdate=added_at`;
    - `unique_id=f"rssphaser-saved-{saved.pk}"`, so undo after remove keeps the same id;
    - `categories=[source_label]`.
  - Never comments, never `article.html`.
- **`views.py`:**
  - `_feed_response(request, state, render)`, where `state = (etag, newest)` and `render` is a zero-argument callable, so both scopes share the headers, the 304 logic and the cache rules;
  - `_collection_state(collection)` uses Max(`added_at`), the count of live items and the collection id, with the prefix `"collection:"`;
  - `feed_rss` dispatches on `link.scope`. The feed title is `f"{LINK_FEED_TITLE}: {collection.name}"`.
  - A client-note edit changes no ETag until the next add or remove. This is documented, accepted, and named in the test.

- [ ] **Step 1: Failing tests:**
  - `test_collection_feed_lists_live_items_with_notes_only` (no comment, no upstream HTML, a `javascript:` link dropped);
  - `test_collection_feed_conditional_get_answers_304`;
  - `test_collection_feed_headers_match_inbox_feed`;
  - `test_collection_link_stops_when_creator_loses_ownership`;
  - `test_collection_link_stops_when_collections_switched_off`;
  - `test_transfer_revokes_collection_links`;
  - `test_deleting_collection_removes_its_links`;
  - `test_scope_constraint`;
  - `test_collection_links_count_toward_the_feed_link_quota`;
  - `test_token_redacted_in_access_log` (the existing redaction pattern covers the path).
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Serve a collection through its own feed link`.

### Task 10: Collection feed links on the collection page

**Files:**
- Create:
  - `rssphaser/library/views_feeds.py`;
  - template `library/_feeds.html`;
  - tests `rssphaser/library/tests/test_feed_links.py`.
- Modify:
  - `rssphaser/library/urls.py`;
  - `rssphaser/library/views.py` (detail context);
  - `templates/library/detail.html`;
  - `templates/feeds/settings.html` (a "Shows" column: "Inbox" or "Collection: <name>");
  - `rssphaser/feeds/forms.py` (reuse `FeedLinkForm`'s label field through a small `CollectionFeedLinkForm`, label only).

**Interfaces — Produces:**
- URL names:
  - `collection_feed_new` (POST `<int:pk>/feeds/new/`);
  - `collection_feed_revoke` (POST `<int:pk>/feeds/<int:link_pk>/revoke/`).

  Both use `collection_role_or_404(user, pk, minimum="owner")`. The link is looked up with `collection=access.collection`; anything else is 404.
- The new address is shown once through the session, with the same key and pattern as `feed_settings` (`NEW_URL_SESSION_KEY` moves to `feeds/services.py`).
- The panel, for owners only, lists every active and revoked link of the collection: label, creator, created, last used, Revoke. It explains: "Anyone with this address can read this collection's titles, links and client notes. Comments are never included."
- Editors and viewers do not see the panel.

- [ ] **Step 1: Failing tests:**
  - `test_owner_creates_link_and_sees_address_once`;
  - `test_editor_viewer_and_stranger_get_404`;
  - `test_any_owner_sees_and_revokes_collection_links`;
  - `test_link_of_another_collection_is_404`;
  - `test_feed_settings_page_names_the_collection`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run → PASS. Commit `Let collection owners share a collection by feed link`.

### Task 11: Live check, browser test, documentation, CHANGELOG

**Files:**
- Modify:
  - `.github/workflows/live-check.yml`: extend the existing workflow, do not add a second. Add `ADAPTER_CISA_KEV_LIVE: "1"` and `ADAPTER_NVD_LIVE: "1"`, and `NVD_API_KEY: ${{ secrets.NVD_API_KEY }}` on the `check_adapters` step (empty when the secret is unset, so the keyless path is checked);
  - `rssphaser/sources/management/commands/check_adapters.py`: `check_live` also fails on `result.skipped_items > 0` or a KEV result with an empty `kev_catalog`. It prints `"<n> items, <k> KEV entries, <s> severities, first: <title>"`;
  - `rssphaser/sources/tests/test_check_adapters.py`;
  - `rssphaser/core/tests/test_browser.py`;
  - `docs/USER_GUIDE.md`:
    - the KEV and NVD source types (KEV: "keep every item" is the usual choice);
    - the badges, the bonus values (`KEV_BONUS`, `SEVERITY_BONUS`), priority order;
    - "also reported by", and its 30-day and roundup limits;
    - collection feed links and what they carry;
  - `docs/ADMIN_GUIDE.md`:
    - the two switches; KEV is polled instance-wide once switched on;
    - `NVD_API_KEY`: optional, why it helps, what 403 means;
    - the live-check workflow and its `NVD_API_KEY` secret;
  - `docs/ADAPTERS.md`: `severity_facts`, `kev_catalog`, `polled_without_subscription`, mark the KEV/NVD field names "not verified against the live service" until the first green live check;
  - `docs/ARCHITECTURE.md`: the facts table, the priority sweep job, read-time grouping, the collection feed scope;
  - `docs/security/privacy-data-map.md`: collection feed links (creator, label, last used; the content is visible to anyone holding the link);
  - `docs/security/threat-model.md`: collection feed token leakage and its controls; the NVD key as a secret;
  - `CHANGELOG.md` ("Unreleased: v2.3.0").
- Another agent may be editing `docs/` and `rssphaser/digests/` while M7 starts: read each doc fresh just before editing it, and touch only the M7 sections.

- [ ] **Step 1: Failing tests:**
  - `test_live_check_fails_on_skipped_records`;
  - `test_live_check_fails_on_empty_kev_catalog`;
  - browser test `test_inbox_badges_priority_and_collection_feed_in_place`:
    - switches on;
    - seed `VulnerabilityInfo` (one KEV CVE, one critical), an RSS article and a KEV article with the same CVE;
    - the inbox shows "Actively exploited", "Critical" and "Also reported by 1 source";
    - choose "Highest priority first": the KEV item comes first;
    - on a collection page create a feed link and see its address once;
    - layout and CSP checks as in the existing browser tests, at both viewports.
- [ ] **Step 2:** Run → FAIL. Implement. Write the docs; every claim must be checked against the code.
- [ ] **Step 3:** Run `run-v2-tests.sh`, ruff, `makemigrations --check` and the browser tests.
- [ ] **Step 4: Commit** `Check KEV and NVD live, document M7`. Push; all CI jobs must pass. Ask the maintainer to run "Live adapter check" by hand once and record the result in the ledger.

---

## End of M7

- All CI jobs are green and the branch is pushed. The whole-milestone review is done, including the readability and duplication sweep and a check that every "confirm at build" row above was settled by a green live check, or is still listed as open.
- Maintainer steps:
  - run the live-check workflow by hand, optionally with an `NVD_API_KEY` secret;
  - replace the hand-built fixtures with trimmed real responses from that run.
- Not in M7:
  - badges in digest emails and in the inbox RSS feed;
  - KEV data carried inside NVD records (`cisaExploitAdd`, seen in `nvdlib`; the KEV adapter stays the single source);
  - pruning `VulnerabilityInfo` (public data, small rows);
  - Debian and Red Hat trackers (§3.6 item 5);
  - hiding or merging duplicates in the inbox.
