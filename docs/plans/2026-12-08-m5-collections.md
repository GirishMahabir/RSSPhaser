# M5 — v2.1.0 Collections Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let members save matched articles into collections, by hand or through auto-save rules; keep client notes and internal comments; add articles by link; share a collection with chosen users as viewer or editor; transfer ownership safely.

**Architecture:** A new app `rssphaser.library` (named so because `collections` clashes with Python's standard library) owns five models and splits its logic by responsibility: `permissions.py` (one access helper), `services.py` (collection lifecycle), `items.py` (saved articles and comments), `by_link.py` (fetch one page through the safe client), `autosave.py` (rules, evaluated in the polling transaction), `sharing.py` (shares and transfer). Views stay thin and call these modules; every action works without JavaScript and answers an htmx fragment when htmx asks, like the inbox. The whole feature sits behind an instance switch that is off by default.

**Tech Stack:** M4 stack. No new dependency.

**Spec:** `docs/V2_DESIGN.md` §3.2 (ownership), §3.3 (`library` models), §3.4 (saved articles never pruned), §3.7 (authorization helper `collection_role_or_404`, user deletion), §3.9 (collections and auto-save), §3.11 (feature switches, events), §4 (Collections page, inbox "saved" filter), §6 (export, privacy), §12 (authorization, auto-save, browser tests), §15 rulings. Mockup: `docs/mockups/collection.html`.

## Global Constraints

- Everything in the M1–M4 Global Constraints still binds:
  - settings come only from the environment;
  - the ORM only;
  - a strict CSP: no inline scripts or styles;
  - every user-facing string is translated;
  - tests run on SQLite, MariaDB and PostgreSQL through `/tmp/claude-0/s/423768564341/scratchpad/run-v2-tests.sh`;
  - tests never depend on database text ordering;
  - no outside network in tests;
  - v1 files (`app/`, root `Dockerfile`, root compose, `requirements*.txt`, `config.yaml`) are never modified.
- **Readability standard (maintainer, binding):**
  - short functions with one job and plain names;
  - no dense one-liners;
  - no duplicated logic: one helper in one place. One access helper; one "save an article into a collection" path shared by manual saves, rules and links; one position helper.
  - thin views calling services;
  - comments say why.
  - Reviewers treat violations as Important.
- **Feature switch:** `InstanceSettings.collections_enabled`, default **off** (§3.11: only `rss` is on by default). While it is off:
  - every library URL answers 404;
  - the navigation entry and the inbox save controls are hidden;
  - auto-save rules are not evaluated.
- **Roles (§3.9, decided 2026-12-06):**

  | Who | Role on the collection |
  |---|---|
  | Members with role `owner` or `admin` in the owning workspace | **owner** |
  | Workspace members with role `member` | **editor** |
  | Others with a share | the share's role |
  | Everyone else | none: **404**, never 403 |

  - Viewers read.
  - Editors also add and remove articles, client notes and comments by hand.
  - Only owners manage shares, auto-save rules, renaming, deletion and transfer.
  - A user below the role an action needs gets 404 too, like `workspace_role_or_404`.
- **Content rules:**
  - The client note may go into digests (M6).
  - Comments are internal and never leave the app. They are a separate model, so no digest query can reach them by accident.
- **Data rules:**
  - An article held by a collection is never pruned (§3.4).
  - Removal is a soft removal with a 24-hour undo window, then retention deletes the row.
  - Links are rendered only through `safe_link` (http/https).
- **Events and audit:**
  - Every save records `article.saved` through `record_event`.
  - Sharing, share-role changes, unsharing and transfer are audit actions: an access grant is security-relevant.

## Review Focus

1. **A user whose share was revoked or downgraded posts from a page still open.** Expected: 404, nothing changes. Test: Task 7 `test_revoked_or_downgraded_user_post_changes_nothing`.
2. **The same article is saved twice into one collection** (a double click, or a rule plus a manual save). Expected: one row. A manual save with a note updates only the note. Test: Task 3 `test_saving_twice_keeps_one_row`.
3. **Retention runs after the article's inbox item has expired.** Expected: the article stays and the collection still shows it. Test: Task 1 `test_retention_keeps_saved_articles`.
4. **A collection is transferred while the old owner's auto-save rule targets it.** Expected: the rule is disabled and never saves into the new owner's collection. Test: Task 7 `test_transfer_disables_previous_owners_rules`.
5. **A wordlist is deleted while it is an auto-save rule's only list.** Expected: the rule is disabled, never left running with no terms, and the wordlist's usage page lists the rule before deletion. Test: Task 6 `test_deleting_a_rules_only_wordlist_disables_it`.

---

### Task 1: Library models, switch, quotas, access helper, retention

**Files:**
- Create:
  - app `rssphaser/library/` (`apps.py`, `models.py`, `permissions.py`, `migrations/0001_initial.py`, `tests/`);
  - `rssphaser/core/migrations/0009_collections_switch_and_quotas.py`.
- Modify:
  - `rssphaser/settings.py` (`INSTALLED_APPS`);
  - `rssphaser/core/models.py` (`collections_enabled`, `quota_collections_per_workspace=100`, `quota_auto_save_rules_per_workspace=50`);
  - `rssphaser/core/admin.py` (put the switch in the "Features" group and the quotas in the "Quotas" group);
  - `rssphaser/core/quotas.py` (`"collections"`, `"auto_save_rules"` in `LIMIT_FIELDS` and `MESSAGES`);
  - `rssphaser/core/context.py` (add `collections_enabled` to the context);
  - `rssphaser/sources/retention.py`.

**Interfaces — Produces:**
- **`Collection`:**
  - `workspace` FK, CASCADE, `related_name="collections"`;
  - `name` (120 characters);
  - `name_key`, an `ExactCharField` filled with `normalized_key(name)`, the same pattern as `KeywordList`; unique per workspace;
  - `description` (blank allowed, 1,000 characters at most, checked by a validator);
  - `created_at`.
- **`CollectionShare`:**
  - `collection` FK, CASCADE, `related_name="shares"`;
  - `user` FK, CASCADE, `related_name="collection_shares"`;
  - `role`: `viewer` or `editor`;
  - `created_at`;
  - unique (`collection`, `user`).
- **`SavedArticle`:**
  - `collection` FK, CASCADE, `related_name="saved_articles"`;
  - `article` FK, **PROTECT**, `related_name="saved_in"`;
  - `added_by` FK to the user, SET_NULL, nullable;
  - `added_at`;
  - `via`: `manual`, `rule` or `link`;
  - `rule` FK to `AutoSaveRule`, SET_NULL, nullable;
  - `matched_terms` (JSON list);
  - `client_note` (blank allowed, 2,000 characters at most);
  - `source_label` (255 characters; the label the saver saw, so viewers in other workspaces see a name without reading the owner's subscriptions);
  - `position` (int);
  - `removed_at` (nullable);
  - unique (`collection`, `article`); index (`collection`, `position`).
- **`Comment`:**
  - `saved_article` FK, CASCADE, `related_name="comments"`;
  - `author` FK, SET_NULL, nullable;
  - `author_label` (150 characters);
  - `text` (2,000 characters at most);
  - `created_at`.
- **`AutoSaveRule`:**
  - `workspace` FK, CASCADE, `related_name="auto_save_rules"`;
  - `name` (120 characters);
  - `target` FK to `Collection`, SET_NULL, nullable, `related_name="auto_save_rules"`;
  - `keyword_lists` M2M to `filtering.KeywordList`, `related_name="auto_save_rules"`;
  - `subscriptions` M2M to `sources.Subscription`, blank allowed, `related_name="auto_save_rules"`; empty means all sources;
  - `match_in`: `title` or `title_body`, default `title_body`;
  - `enabled` (default True);
  - `created_at`.
- **`permissions.py`:**
  - `ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}`;
  - `role_for(user, collection) -> str | None`, following the Global Constraints table;
  - `@dataclass(frozen=True) CollectionAccess(collection, role)`;
  - `collection_role_or_404(user, pk: int, minimum: str = "viewer") -> CollectionAccess`. It raises 404 when the switch is off, when the user is signed out, when the collection is unknown, or when the role is below `minimum`;
  - `collections_for(user, minimum: str = "viewer") -> QuerySet[Collection]`, which gives every collection the user can reach at that role, in one query;
  - `collections_enabled_or_404() -> None`.
- **Retention:**
  - `_articles_no_longer_needed` excludes articles with any `saved_in` row;
  - `prune` deletes `SavedArticle` rows whose `removed_at` is older than `UNDO_WINDOW = timedelta(days=1)` (defined in `library/models.py`), counted as `"saved_articles_removed"`.

- [ ] **Step 1: Failing tests.**
  - `test_role_for_owner_member_share_and_stranger`;
  - `test_collection_role_or_404_hides_existence` (unknown pk, another workspace's pk and too low a role all raise `Http404`);
  - `test_switch_off_hides_every_collection`;
  - `test_collections_for_lists_own_and_shared_once`;
  - `test_retention_keeps_saved_articles` (the inbox item has expired and the article sits only in a collection, so after `prune` the article still exists);
  - `test_retention_deletes_rows_removed_over_a_day_ago`;
  - `test_collection_name_unique_per_workspace_ignoring_case`;
  - `test_quota_messages_for_collections_and_rules`.
- [ ] **Step 2–4:** Run → FAIL. Implement. Run → PASS. Run `makemigrations --check` after creating the two migrations, then `run-v2-tests.sh` and ruff.
- [ ] **Step 5: Commit** `Add the library models, the collections switch and the access helper`.

### Task 2: Collection pages

**Files:**
- Create:
  - `rssphaser/library/services.py`, `forms.py`, `urls.py`, `views.py`;
  - templates `rssphaser/templates/library/list.html`, `detail.html`, `confirm_delete.html`;
  - tests `rssphaser/library/tests/test_collection_pages.py`.
- Modify:
  - `rssphaser/urls.py` (`w/<slug:slug>/collections/`);
  - `rssphaser/templates/includes/nav.html` (a "Collections" entry when `collections_enabled` and a workspace are present, `nav_section="collections"`).

**Interfaces — Consumes:** Task 1. **Produces:**
- `services.create_collection(workspace, name, description="") -> Collection`. It checks the `collections` quota.
- `services.update_collection(collection, *, name, description) -> None`.
- `services.collection_usage(collection) -> list[AutoSaveRule]`, the rules targeting the collection (digests are added in M6).
- `services.delete_collection(collection) -> None`. Rules targeting the collection are disabled before the delete; SET_NULL detaches them.
- URL names:
  - `collection_list` (`""`);
  - `collection_new` (`new/`);
  - `collection_detail` (`<int:pk>/`);
  - `collection_edit` (`<int:pk>/edit/`);
  - `collection_delete` (`<int:pk>/delete/`).
- The `<slug>` is the viewer's own workspace, used for navigation. The views check membership of `<slug>` **and** the collection role.
- The list page shows "Your collections", with item counts that leave out removed items, and "Shared with you", with each share's role.
- The detail page shows the header (name, item count, owner workspace name, number of shares). The items, share and rules sections follow the mockup and are filled by Tasks 4, 6 and 7.

- [ ] **Step 1: Failing tests.**
  - `test_owner_creates_renames_and_deletes`;
  - `test_delete_confirmation_lists_rules_and_disables_them`;
  - `test_viewer_and_editor_cannot_rename_or_delete` (404);
  - `test_stranger_gets_404_on_every_collection_url`;
  - `test_list_shows_own_and_shared_with_counts`;
  - `test_pages_404_while_switch_off_and_nav_hidden`;
  - `test_collection_quota_refusal_is_shown`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run `run-v2-tests.sh`. Commit `Add the collection pages`.

### Task 3: Save from the inbox

**Files:**
- Create:
  - `rssphaser/library/items.py`;
  - tests `rssphaser/library/tests/test_saving.py`.
- Modify:
  - `rssphaser/articles/forms.py` (`InboxFilterForm.saved` BooleanField, "Saved only");
  - `rssphaser/articles/services.py` (`filter_items` handles `saved`);
  - `rssphaser/articles/views.py` (bulk action `save`; a `save` URL per item);
  - `rssphaser/articles/urls.py`;
  - templates `articles/_item.html` (a "Saved" chip), `_preview.html` (a "Save to" select plus a note), `inbox.html` (a bulk "Save selected to").

**Interfaces — Consumes:** Task 1 (`collections_for(user, "editor")`). **Produces:**
- `items.save_article(collection, article, *, via, added_by=None, rule=None, matched_terms=(), client_note="", source_label="") -> tuple[SavedArticle, bool]`. This is **the one save path**, used by manual saves, rules and links:
  - a new article is appended with `position = next_position(collection)`;
  - an existing row that is not removed returns `created=False` and updates `client_note` only when a non-empty note is given;
  - a removed row is revived by a manual or link save (`removed_at=None`, appended at the end), never by a rule (a person removed it on purpose);
  - every new save or revival records `article.saved` with `{"collection_id", "saved_article_id"}` on the collection's workspace.
- `items.next_position(collection) -> int`: the highest position, removed rows included, plus 1.
- `items.save_inbox_items(user, workspace, item_ids, collection, *, client_note="") -> int`:
  - it accepts only items of `workspace`;
  - `source_label` is the item's subscription label, or the article link's host when the subscription is gone (`InboxItem.subscription` is nullable). One helper, `items.label_for(inbox_item) -> str`, decides this; Task 6 reuses it;
  - it returns how many were newly saved.
- The inbox filter `saved` keeps only items whose article is saved, and not removed, in a collection of this workspace.
- The save controls appear only when the switch is on. The collection choices come from `collections_for(user, "editor")`. A collection id outside that set gets 404.

- [ ] **Step 1: Failing tests.**
  - `test_save_single_item_with_note`;
  - `test_bulk_save_selected`;
  - `test_saving_twice_keeps_one_row`;
  - `test_save_into_shared_collection_as_editor_but_not_as_viewer`;
  - `test_save_refuses_other_workspaces_items`;
  - `test_saved_filter_and_chip`;
  - `test_save_records_article_saved_event`;
  - `test_save_controls_hidden_while_switch_off`.
- [ ] **Step 2–5:** Run → FAIL. Implement. The existing inbox tests must still pass unchanged. Run `run-v2-tests.sh`. Commit `Save inbox items into collections`.

### Task 4: Collection items — notes, order, remove and undo, move, comments

**Files:**
- Modify `rssphaser/library/items.py`, `urls.py`, `views.py` (or a new `views_items.py` when `views.py` grows past one screen of views).
- Templates `library/_items.html`, `library/_item.html`.
- Tests `rssphaser/library/tests/test_items.py`.

**Interfaces — Consumes:** Task 3 (`save_article`, `next_position`). **Produces:**
- **Visible items:** `items.visible_items(collection) -> QuerySet[SavedArticle]` gives the rows that are not removed, ordered by `position` then `pk`, with the article and the comments (and their authors) loaded.
- **Client note:** `items.set_note(saved, text) -> None`.
- **Order:**
  - `items.move_up(saved) -> None` and `items.move_down(saved) -> None` swap positions with the visible neighbour;
  - at either end they do nothing.
- **Remove and undo:**
  - `items.remove(saved) -> None` sets `removed_at`;
  - `items.undo_remove(saved) -> bool` works only within `UNDO_WINDOW` and returns False after it.
- **Move:** `items.move_to(saved, target: Collection) -> None`.
  - When the target has no row for the article, the row changes collection and goes to the end; its comments move with it.
  - Otherwise the target's row is revived if it was removed, and the source row is soft-removed.
- **Comments:**
  - `items.add_comment(saved, author, text) -> Comment` fills `author_label` from the username;
  - `items.delete_comment(comment) -> None`.
- **Rules:**
  - Note, order, remove, undo, move and comments need **editor**.
  - A move needs editor on both collections.
  - A comment may be deleted by its author or by the owner.
- **The page:**
  - the title links through `safe_link`; then come the source label, the date and the client note (labelled "Client note (may go in digests)");
  - comments are labelled "Internal comment (never emailed)";
  - viewers see no edit controls.
  - After a remove, a flash message offers an **Undo** form (POST).

- [ ] **Step 1: Failing tests.**
  - `test_note_edit_needs_editor`;
  - `test_move_up_and_down_and_ends`;
  - `test_remove_then_undo_restores_position_and_comments`;
  - `test_undo_after_window_refused`;
  - `test_move_to_other_collection_needs_editor_on_both`;
  - `test_move_when_target_already_has_article`;
  - `test_comments_add_and_delete_rights`;
  - `test_viewer_sees_no_controls_and_gets_404_on_posts`;
  - `test_javascript_link_never_rendered`.
- [ ] **Step 2–5:** Run → FAIL. Implement. Run `run-v2-tests.sh`. Commit `Edit notes, order, remove, move and comment on collection items`.

### Task 5: Add an article by link

**Files:**
- Create `rssphaser/library/by_link.py` and tests `rssphaser/library/tests/test_by_link.py`.
- Modify:
  - `rssphaser/sources/http.py` (`SafeHttpClient(..., total_timeout: float = TOTAL_TIMEOUT)`, which replaces the fixed constant in `get`);
  - `rssphaser/core/throttle.py` (`ADD_BY_LINK = Limit("add-by-link", 20, 10 * 60)`, included in `LONGEST_WINDOW_SECONDS`);
  - the library views, urls and `library/_add_by_link.html`.

**Interfaces — Consumes:** `SafeHttpClient`, `safe_link`, `canonical_url`, `sanitize_html`, `NormalizedItem`, `article_fields` (`articles/building.py`), `save_article` (Task 3). **Produces:**
- Constants: `LINK_SOURCE_KIND = "link"`, `LINK_TIMEOUT_SECONDS = 10` (§5), `LINK_MAX_BYTES = 2 * 1024 * 1024`.
- `by_link.link_source() -> Source`: one instance-wide source, created on first use:
  - `kind="link"`, `config={}`, `fetch_key = sha256("added-by-link")`;
  - it has no subscription, so the scheduler never polls it.
- `class LinkError(Exception)`: its message is fit to show to the user.
- `by_link.article_for_link(url: str, *, http: SafeHttpClient | None = None) -> Article`:
  - it refuses anything other than http and https;
  - `dedup_id = sha256(canonical_url(url))` as hex;
  - an existing article is returned without fetching;
  - otherwise it fetches **outside any transaction** and keeps any 2xx answer. Other statuses and every `FetchError` raise `LinkError`, with no address detail beyond the host.
  - From an HTML answer it takes the title (`og:title`, else `<title>`, else the URL) and the summary (`og:description`, else the `description` meta tag), through a small `HTMLParser` subclass.
  - The summary is escaped into one `<p>` and passed through `sanitize_html`; the text is the summary.
  - A non-HTML answer is saved with the URL as its title and no text.
- The view `collection_add_link`:
  - editor role, the throttle per user, then `save_article(..., via="link", source_label=<host of the link>)`;
  - a `LinkError` re-renders the form with the message.

- [ ] **Step 1: Failing tests** (inject a fake `SafeHttpClient` that returns canned results).
  - `test_adds_page_with_title_and_summary`;
  - `test_existing_link_reused_without_fetch`;
  - `test_non_html_saved_with_url_title`;
  - `test_error_status_and_fetch_error_shown`;
  - `test_private_address_refused` (the real client refuses 127.0.0.1 before any connection);
  - `test_non_http_scheme_refused`;
  - `test_link_source_is_never_polled` (the due-source query never selects it);
  - `test_add_by_link_throttled`;
  - `test_total_timeout_is_configurable` (the deadline uses the given seconds, with a fake clock).
- [ ] **Step 2–5:** Run → FAIL. Implement. Run `run-v2-tests.sh`. Commit `Add articles to a collection by link`.

### Task 6: Auto-save rules

**Files:**
- Create `rssphaser/library/autosave.py`, the rule form in `forms.py`, template `library/_rules.html`, and tests `rssphaser/library/tests/test_autosave.py`.
- Modify:
  - `rssphaser/sources/pipeline.py` (one call after `_create_inbox_items`);
  - `rssphaser/filtering/services.py` (`delete_list` disables rules left without a list; `rules_using(keyword_list)` reads the reverse relation `auto_save_rules`, so filtering never imports library);
  - the filtering usage template `filtering/_usage.html` (also lists the rules);
  - `rssphaser/core/throttle.py` (`APPLY_RULE = Limit("apply-rule", 10, 10 * 60)`).

**Interfaces — Consumes:** `compile_lists`, `match` (filtering), `save_article` (Task 3). **Produces:**
- `autosave.create_rule(collection, *, name, keyword_lists, subscriptions=(), match_in="title_body") -> AutoSaveRule`:
  - it runs for the owner only, and `workspace = collection.workspace`;
  - the lists and subscriptions must belong to that workspace, otherwise a ValidationError;
  - it checks the `auto_save_rules` quota.
- `autosave.set_enabled(rule, enabled: bool) -> None` and `autosave.delete_rule(rule) -> None`.
- `autosave.save_by_rules(inbox_item_ids: list[int]) -> int`. It is called by the pipeline inside the poll's transaction:
  - it does nothing while the switch is off;
  - it loads the items, then the enabled rules of their workspaces, with lists and subscriptions prefetched; each rule set is compiled once;
  - for each item and rule, it checks that the target exists, that `target.workspace_id == rule.workspace_id` (checked at every evaluation) and that the item's subscription is in scope (an empty scope means all);
  - it matches on the title only, or on the title and the body, as the rule says;
  - on a match it calls `save_article(via="rule", rule=rule, matched_terms=result.terms, source_label=items.label_for(item))`. An item whose subscription is gone matches only rules with an empty scope.
- `autosave.apply_to_recent(rule, days: int = 7) -> int`: the same evaluation over the workspace's inbox items matched in the last `days` days. It is owner only and throttled.
- **Pipeline:** `_store_items` calls `save_by_rules` with the flattened new inbox ids. Nothing else in the pipeline changes.

- [ ] **Step 1: Failing tests.**
  - `test_rule_saves_matching_new_item_once` (two polls of the same item give one row);
  - `test_rule_respects_source_scope`;
  - `test_title_only_rule_ignores_body`;
  - `test_rule_records_rule_and_terms`;
  - `test_rule_never_revives_a_removed_item`;
  - `test_rule_needs_target_in_its_workspace` (a forged target from another workspace saves nothing);
  - `test_only_owner_creates_rules` (editor and viewer get 404);
  - `test_apply_to_last_7_days`;
  - `test_rules_off_while_switch_off`;
  - `test_deleting_a_rules_only_wordlist_disables_it` (the usage page lists the rule first);
  - `test_poll_with_rules_still_one_transaction` (a failure inside `save_by_rules` rolls the whole poll back and records the error, like any storage failure).
- [ ] **Step 2–5:** Run → FAIL. Implement. The pipeline tests must pass unchanged. Run `run-v2-tests.sh`. Commit `Add auto-save rules`.

### Task 7: Sharing and ownership transfer

**Files:**
- Create `rssphaser/library/sharing.py`, the share forms, template `library/_share.html`, and tests `rssphaser/library/tests/test_sharing.py`.
- Modify `rssphaser/core/audit.py` (`COLLECTION_SHARED`, `COLLECTION_SHARE_CHANGED`, `COLLECTION_UNSHARED`, `COLLECTION_TRANSFERRED`), and the library views and urls.

**Interfaces — Consumes:** Tasks 1, 6; `record`, `record_event`, `core.mail.send`, `absolute_url`. **Produces:**
- `class SharingError(Exception)`: its message is fit to show to the user.
- `sharing.share(collection, identifier: str, role: str, *, request) -> CollectionShare`:
  - the identifier is a username or an email address, matched case-insensitively and exactly, among **active** users only;
  - it refuses the collection's own owners;
  - an existing share changes its role;
  - it records the audit entry, and the event `collection.shared` on the recipient's personal workspace;
  - an unknown or inactive user raises `SharingError("No active user has that name or address.")`.
- `sharing.set_role(share, role, *, request)` and `sharing.unshare(share, *, request)`, both audited.
- `sharing.transfer(collection, new_owner, *, request) -> None`. The new owner must currently hold a share. In one transaction:
  1. the collection moves to `new_owner`'s personal workspace; when that workspace already has the same `name_key`, a `SharingError` asks the owner to rename first;
  2. the new owner's share is deleted;
  3. the acting user gets an **editor** share;
  4. every rule of the old workspace that targets the collection is disabled;
  5. an audit entry is recorded, plus a `collection.transferred` event on both workspaces.

  After the commit (`transaction.on_commit`), both users get an email when they have an address. A failed send never undoes the transfer.
- Every view is owner only. The share list shows each user's display name, or username, and role.

- [ ] **Step 1: Failing tests.**
  - `test_owner_shares_by_username_or_email`;
  - `test_share_refuses_inactive_unknown_and_owner`;
  - `test_role_change_and_unshare_audited`;
  - `test_shared_user_sees_collection_with_role`;
  - `test_revoked_or_downgraded_user_post_changes_nothing`;
  - `test_transfer_moves_collection_and_keeps_old_owner_as_editor`;
  - `test_transfer_disables_previous_owners_rules`;
  - `test_transfer_refused_on_name_clash`;
  - `test_transfer_emails_both_after_commit` (Django's `locmem` outbox, with `captureOnCommitCallbacks`);
  - `test_only_owner_manages_shares` (404 for editor, viewer and stranger).
- [ ] **Step 2–5:** Run → FAIL. Implement. Run `run-v2-tests.sh`. Commit `Share collections and transfer their ownership`.

### Task 8: User deletion guard, export, browser test, documentation

**Files:**
- Modify:
  - `rssphaser/accounts/admin.py` (`UserAdmin`):
    - `has_delete_permission(request, obj)` is False while `obj`'s personal workspace owns any collection;
    - a read-only field on the change page explains "Transfer or delete this user's N collections before deleting the account";
    - remove the `delete_selected` bulk action for users;
  - `rssphaser/accounts/export.py` (export format version 2):
    - per workspace, `"collections"` with name, description and items (title, link, client note, added at, via), the user's **own** comments only, and the number of shares, with no other user's name;
    - top level, `"shared_with_me"` with each collection's name and role;
  - `rssphaser/core/tests/test_browser.py`;
  - `docs/USER_GUIDE.md` (a Collections section: roles, client note versus comment, undo, add by link, rules, sharing, transfer);
  - `docs/ADMIN_GUIDE.md` (the switch, the two quotas, the deletion rule);
  - `docs/ARCHITECTURE.md` (the library app and its modules);
  - `CHANGELOG.md` ("Unreleased — v2.1.0");
  - `.env.v2.example` only if a new variable appears (none is expected).
- Tests: `rssphaser/accounts/tests/test_admin.py`, `test_export.py`.

**Interfaces — Consumes:** everything above. **Produces:** no new code interface.

- [ ] **Step 1: Failing tests.**
  - `test_user_owning_collections_cannot_be_deleted`;
  - `test_user_without_collections_still_deletable`;
  - `test_export_includes_collections_without_other_users_details`;
  - browser test `test_collection_save_and_add_by_link_in_place`:
    - the switch is on;
    - save an item from the inbox;
    - open the collection;
    - edit the note;
    - remove, then undo;
    - add by link with an injected fake client, or a `live_server` page served locally with `allow_private_networks` set for the test only;
    - check the layout and that the CSP has no violations, as in the existing browser tests.
- [ ] **Step 2:** Run → FAIL. Implement. Write the docs; every claim must be checked against the code.
- [ ] **Step 3:** Run `run-v2-tests.sh` and ruff, then the browser tests (`pytest -m browser` or however the existing file selects them).
- [ ] **Step 4: Commit** `Guard user deletion, export collections and document them`. Push and confirm that all 8 CI jobs pass.

---

## End of M5

- All CI jobs green; the branch pushed; whole-milestone review done, including the readability and duplication sweep.
- Not in M5:
  - digests that use collections (M6);
  - a collection feed link (M7, §3.8 "Later");
  - team workspaces;
  - automatic notification of shares by email (sharing records an event; only a transfer emails).
