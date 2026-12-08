# Upgrading from RSSPhaser v1 to v2

This guide is for the person who runs a v1 (Flask) installation and moves it to v2 (Django). It
covers the import, the staging trial, the load test, the go/no-go checklist, the switch-over and
the rollback. For running v2 day to day, see the [operator guide](OPERATIONS_V2.md).

## How to read this guide

- Every command is marked **run here** (run in the container where this guide was written, and
  the result is stated) or **not run here**. That container has no Docker daemon, so every
  `docker compose` command is **not run here**.
- Where something could not be confirmed in the code, the text says **not verified**.
- Words in short:
  - v1 is the Flask version; v2 is the Django version.
  - A dump is a file with the whole database as SQL (Structured Query Language) text.
  - Staging is a separate host where v2 runs on a copy of production data before the switch.
  - UTC is Coordinated Universal Time; SSH is Secure Shell.
  - The go/no-go checklist is the list of checks that must all pass before the switch-over.
- The design behind this guide is [V2_DESIGN.md §8](V2_DESIGN.md#8-production-migration-v1--v2).
  Promoting v2 to the root file names (`Dockerfile`, `docker-compose.yml`) is **not part of this
  guide**: it happens later, as its own change, after the switch-over
  ([V2_DESIGN.md §15, ruling 2](V2_DESIGN.md#15-full-v2-build-maintainer-instruction-2026-12-06)).
  Until then v1 and v2 sit side by side, and merging the v2 branch changes nothing in production.

## The plan in one list

1. Back up v1 production.
2. Set up v2 on a staging host and import the dump.
3. Run the trial for 1 to 2 weeks and compare matches every day.
4. Load-test on a separate database. Rehearse the switch-over, the rollback and a restore.
5. Tick every box of the [go/no-go checklist](#the-gono-go-checklist).
6. Switch over.
7. Watch for 7 days, then move Slack to a feed link and switch the old `/feed.xml` off.

## What moves and what does not

Moves (read by `manage.py import_v1`, `rssphaser/legacy_v1/importer.py`):

- **Sources.** Every v1 source becomes one subscription in the administrator's personal
  workspace.
  - A source that v1 had switched off stays switched off.
  - A v1 source whose address v2 rejects becomes a **disabled placeholder**. A match whose v1
    source was deleted also gets a disabled placeholder. Placeholders keep their matches and are
    never fetched.
- **Keywords.** They go into the workspace's general wordlist, with the same mode (whole word or
  contains) and the same on/off state. Weight is 1. A keyword v2 refuses (for example one with no
  letter or digit, or too long) is **skipped and counted**. A repeated term is skipped and
  counted too.
- **Matches.** Each becomes a stored article and an inbox item with v1's identifier
  (`dedup_id`) and v1's time. v1 stored times without a time zone; they are read as UTC.
- **Settings.** The poll interval and the two retention limits are taken over when v2 accepts
  the value.
- **The legacy feed.** The administrator becomes the "legacy feed user", so `/feed.xml` keeps
  serving the v1 item identifiers.

Does not move:

- **Matched terms.** v1 did not store them, so imported inbox items show **no matched terms**.
  New items matched by v2 do.
- **The administrator's password.** It is not in the dump. Create the administrator on the v2
  stack from `ADMIN_PASSWORD_HASH` (the v1 bcrypt hash), so the v1 password keeps working. The
  administrator must exist before the import (`--owner`).
- **Fetch state** (v1's ETag and last-modified values, last poll result). v2 starts fresh.
- **Every v1 setting except the three above.** v1's other tuning values in `config.yaml` stay
  in v1.
- **Anything outside the database** (reverse proxy, Slack settings, backups).

The import never fetches from the network and never counts against quotas. It is safe to run
again: whatever exists is left alone, so nothing is duplicated.

## Staging rules

The staging host holds production data. These rules come from the design:

- Same access controls as production.
- Dumps travel encrypted (for example over SSH) and are **deleted after the trial**.
- Staging sends **no email to real people**: leave `EMAIL_HOST` unset, or point it at a test
  inbox. (The alert test in the checklist needs a test inbox.)
- Staging is **not reachable by Slack**. Never give Slack a staging address.

## Step 1: back up v1 and take the dump

On the v1 host, in the directory with v1's `docker-compose.yml`, use the backup command of the
[v1 guide](OPERATIONS_V1.md#back-up-the-database) (not run here):

```bash
mkdir -p backups
docker compose exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb-dump --single-transaction --routines --databases "$MARIADB_DATABASE" -uroot' \
  | gzip > "backups/rssphaser-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
```

- The import script accepts this dump as it is, `.sql.gz` or plain `.sql`. It removes the
  `CREATE DATABASE` and `USE` lines that `--databases` writes, so the tables land in the
  throwaway database whatever v1's database is called.
- Copy the file to staging over an encrypted channel and delete it there after the trial.

## Step 2: set up v2 on staging and import

1. Install v2 on the staging host as in the [operator guide](OPERATIONS_V2.md#first-start). For
   the first administrator use the **same user name as in v1** and set `ADMIN_PASSWORD_HASH` to
   v1's hash, so the old password works (see the
   [bootstrap variables](OPERATIONS_V2.md#remove-the-bootstrap-variables-after-the-first-start)).
2. Start the database and run the migration (not run here). The script does not do this:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml run --rm migrate
   ```

   - It starts the database, waits until the database reports healthy, runs `migrate` and
     `bootstrap_admin`, and returns the exit status of `migrate`. (Read from `compose.v2.yml`:
     `migrate` depends on `db` with `condition: service_healthy`. The command itself is **not
     verified**, because Docker is not available here.)
   - **Stop here if this command fails.** Read its output and fix the cause. On staging nothing
     is lost. At the production switch-over v1 is still intact, so roll back by restarting v1
     (see [Rollback](#rollback)).
3. Dry run first (not run here). It runs the whole import, prints the report and saves nothing:

   ```bash
   deploy/import-v1.sh import backups/rssphaser-<time>.sql.gz admin --dry-run
   ```

   `admin` is the v2 user name that receives the data. Run the script from the directory that
   holds `compose.v2.yml` and `.env.v2`. To use other files, set `V2_COMPOSE_FILE` and
   `V2_ENV_FILE` **inline for that one command**, for example
   `V2_COMPOSE_FILE=other.yml deploy/import-v1.sh ...`. Never `export` them: the script uses its
   own `V2_` names so that they cannot clash with Docker Compose's `COMPOSE_FILE`, which would
   point a later v1 command in the same shell at the v2 stack.
4. Read the report (below). If it looks right, run it for real (not run here):

   ```bash
   deploy/import-v1.sh import backups/rssphaser-<time>.sql.gz admin
   ```
5. Imported matches arrive in the inbox **as unread**.
6. A very large v1 history can be a problem. The import reads every v1 match into memory, and
   the `web` container has `mem_limit: 512m` (read from `compose.v2.yml`). With v1 retention off
   the history can be big enough to exceed it. Time the import on staging first. If it fails, it
   rolls back fully and nothing is saved. How large a history fits is **not verified**.

What the script does (read from `deploy/import-v1.sh` and `compose.v2.yml`):

- It starts a **throwaway MariaDB container** called `v1db` (compose profile `v1import`) with a
  root password it generates for each run, and restores the dump into it.
- It runs `import_v1` (subcommand `import`) or `compare_v1` (subcommand `compare`) in a one-off
  `web` container that reads the `v1db` database.
- It removes `v1db` and its volume on every exit path, and once at the start (a run that was
  killed can leave one behind).
- It never touches the production `db` container for the dump, and v2 never connects to the live
  v1 database.
- Exit status 2 means a usage error or an unreadable dump file.
- Usage: `import-v1.sh import <dump> <owner> [--dry-run]` and
  `import-v1.sh compare <dump> <owner> [compare_v1 options]`.

The CI (continuous integration) job `compose-smoke` runs the dry run, a failing run (unknown
owner), the real run and one `compare` on a small sample dump, and checks that no container or
volume is left behind. That is a CI run, not a run in this container.

### Reading the report

The report prints one `name: value` line each (the names are the fields of `ImportReport`):

- `sources_created`, `sources_reused`: subscriptions made, and ones that already existed (a
  second run, or two v1 sources with one address).
- `placeholders_created`, `placeholder_labels`: disabled placeholders (see above) and the label
  of each one (the v1 source name; "Deleted v1 source N" when v1 kept no name). These are the v1
  sources that stopped polling.
- `keywords_created`, `keywords_skipped`: terms added, and terms skipped (invalid or repeated).
- `articles_created`, `articles_skipped`: articles stored, and ones that already existed or
  whose identifier is too long for the database column (those are left out, not cut).
- `inbox_items_created`: inbox items made.
- `settings_applied`: which settings were taken over.
- `legacy_feed_user`: the user whose feed `/feed.xml` now serves.

After a dry run it prints `dry run: nothing saved`.

### Retention

- v1's retention value of 0 (= off) is **not imported**; v2 keeps its current value (default 90
  days and 5,000 items). v2 has no "off": retention values must be at least 1
  ([administrator guide](ADMIN_GUIDE.md#instance-settings)).
- **Warning:** the daily clean-up runs at 03:15 UTC (read from `run_scheduler.py`). The first one
  after the import trims imported history beyond those limits. This matters when v1 retention
  was off.
- To keep more, raise the limits in the admin (**Instance settings**) **before** the import.

## Step 3: the staging trial (1 to 2 weeks)

- v2 on staging polls the same sources as v1 production, on its own. Both pollers run at
  different moments.
- Every day, compare the identifiers of the items that v1 and v2 matched with `compare_v1`.

### Run `compare_v1`

The command reads a restored v1 dump, so each comparison needs a **fresh dump of v1 production**.
The script restores it into the throwaway database, runs `compare_v1` and removes the database,
with the same safety steps as the import. Everything after the owner goes to `compare_v1`
unchanged (not run here):

```bash
# On the staging host, in the directory with compose.v2.yml and .env.v2.
deploy/import-v1.sh compare rssphaser-<today>.sql.gz admin --since 2026-01-05 --until 2026-01-06
```

Options of `compare_v1` (**run here:** `manage.py compare_v1 --help`):

- `--owner`: the v2 user whose inbox is compared (required).
- `--since`: start of the window, an ISO date or date and time (required). A value without a
  time zone is UTC.
- `--until`: end of the window, exclusive. The default is now.
- `--edge-minutes`: how close to a window edge an item counts as "near an edge". The default is
  the instance's poll interval in minutes.
- `--json`: print one JSON object instead of text.

Choose a `--since` after the import ended. Imported items keep their v1 times, so an earlier
window would compare v1 with its own copy.

### Read the result

The text output has four counts and up to three lists of identifiers:

- `matched`: identifiers both sides have.
- `only in v1`, `only in v2`: identifiers one side has, away from the window edges. **Each one
  needs an explanation** before you go.
- `near edges`: identifiers one side has, with a time within `--edge-minutes` of the start or
  the end of the window.
  - The two pollers ran at different moments, so the other side may have matched the item just
    outside the window.
  - They are **unconfirmed, not explained**. Check each by hand: for example run the comparison
    again with a later `--until`, and see whether the identifier is now on both sides.
- The command **always exits 0**, even with differences. It reports; you judge with the
  [checklist](#the-gono-go-checklist). If you script it, read the lists from `--json`
  (`only_in_v1`, `only_in_v2`, `near_edges`, `matched`).

### During the trial

- Watch the health page (`/admin/health/`, see the
  [operator guide](OPERATIONS_V2.md#health-alerts-and-metrics)): failing sources and overdue
  polling.
- The load test does not measure the network. For real fetch times, each source's last poll
  duration is shown on the source's page in the admin (field `last_duration_ms`).
- Practise the restore and the switch-over steps below on staging.

## Step 4: the load test

Use it to check the budgets in [V2_DESIGN.md §5](V2_DESIGN.md#5-scalability-and-performance):
a polling round of 400 sources inside the 15-minute interval, the inbox page under 500 ms with
5,000 items, and most feed polls answering `304` (not modified).

**Do not run it on the staging copy of production.** `seed_load_test` refuses to run when real
users exist. `--allow-admin` permits exactly one other user, and that user must be an active
superuser. Use an **empty or separate database**. A separate compose project does that, because
it gets its own database volume (not run here):

```bash
docker compose -p rssphaser-loadtest --env-file .env.v2 -f compose.v2.yml run --rm web \
  python manage.py seed_load_test --allow-admin
```

- The `migrate` service of that project creates the administrator again when `ADMIN_*` is set,
  which is why `--allow-admin` is needed.
- Load-test users are recognised by **both** a `loadtest-N` user name **and** an unusable
  password. A real account called `loadtest-3` that has no password would be treated as
  load-test data, and `--remove` would delete it. Never give a real account that name.
- Defaults: 20 users, 400 sources, 5,000 inbox items per workspace.
- The sources use a made-up domain (`loadtest.example.org`) and are never contacted: a canned
  client answers instead of the network.

Then measure (not run here, same project name):

```bash
docker compose -p rssphaser-loadtest --env-file .env.v2 -f compose.v2.yml run --rm web \
  python manage.py benchmark_poll
docker compose -p rssphaser-loadtest --env-file .env.v2 -f compose.v2.yml run --rm web \
  python manage.py benchmark_pages
```

- `benchmark_poll` polls every load-test source twice: a full fetch, then conditional requests.
  `--workers N` sets the threads (default: `FETCH_WORKERS`, which defaults to 5).
- `benchmark_pages` times the inbox page and fetches the feed twice. It needs the static files
  collected, as in the deployed image. The image runs `collectstatic` while it is built; when
  you run from source, run `manage.py collectstatic` first.
- Repeat runs of `benchmark_poll` add data until you remove it.
- Remove everything afterwards (not run here), then the whole project with its volume. Use the
  `-p` name exactly: `down -v` without `-p` would delete the **live** volumes.

  ```bash
  docker compose -p rssphaser-loadtest --env-file .env.v2 -f compose.v2.yml run --rm web \
    python manage.py seed_load_test --remove
  docker compose -p rssphaser-loadtest --env-file .env.v2 -f compose.v2.yml down -v
  ```

**Run here** (SQLite, 2 users, 5 sources, 20 items each): `seed_load_test`, `benchmark_poll
--workers 1`, `benchmark_pages` and `seed_load_test --remove` ran, and the refusal with a real
user (and the `--allow-admin` way round it) behaved as described above.

### Numbers so far

- Measured in the **development container** (MariaDB 10.11, 5 workers, no `collectstatic`), with
  the full size (20 users, 400 sources, 5,000 items per workspace):
  - poll round with a full fetch: 15.4 s for 400 sources;
  - conditional round: 1.4 s, 400 of 400 sources answered `304`;
  - inbox with 5,000 items: median 86 ms, 95th percentile 104 ms (budget: under 500 ms);
  - feed: first request `200`, second `304`.
- These are **not reference-host numbers**, and they leave out the network. The design's
  reference host is 2 virtual processors and 4 GB of memory.
- **The load test on the reference host is still to be done.**

## The go/no-go checklist

Tick every box before the switch-over. These are the checks of
[V2_DESIGN.md §8](V2_DESIGN.md#8-production-migration-v1--v2).

- [ ] **Zero unexplained match differences.** The daily `compare_v1` runs of the trial show no
  `only in v1` or `only in v2` identifiers without an explanation, and every `near edges`
  identifier was checked by hand.
- [ ] **The administrator signs in with the v1 password** on staging. If the hash was refused,
  set a new password with `ADMIN_PASSWORD` instead, or use the sign-in page's password reset
  (needs an email address on the account). The design's "one-time set-password link" fallback
  is **not verified**.
- [ ] **Legacy feed identifiers are identical.** A guid (globally unique identifier) is the
  item identifier in the feed. A guid that only v2 has is the risk: Slack would post that item
  again. The **production check is the gate**, and it is done during the
  [switch-over](#the-switch-over) (step 5), after the import and before v2 polls. The staging
  variant below is only a rehearsal: expect differences, because the two pollers ran at
  different moments. Not run here:

  ```bash
  curl -fsS https://<v1 address>/feed.xml | grep -o '<guid[^>]*>[^<]*</guid>' | sort > v1-guids.txt
  curl -fsS http://127.0.0.1:8000/feed.xml | grep -o '<guid[^>]*>[^<]*</guid>' | sort > v2-guids.txt
  comm -3 v1-guids.txt v2-guids.txt    # differences in either direction
  ```

  Both feeds list at most 200 items.

- [ ] **A backup was restored successfully**: follow
  [Rehearse a restore](OPERATIONS_V2.md#rehearse-a-restore-never-on-the-live-stack).
- [ ] **Alerts fired in a test**, and the email reached the test inbox. Two ways, both **not
  run here**:
  - start no backup service but set `BACKUP_STATUS_DIR=/backups`: about one hour later the
    "backup failed" alert is raised ([alerts](OPERATIONS_V2.md#alerts));
  - or subscribe to an address that always fails: after 5 failed polls in a row the "source
    failing" alert is raised.
  Also use the [test email](OPERATIONS_V2.md#email) action.
- [ ] **The rollback was rehearsed** (see [Rollback](#rollback)).

Also done before the switch (not on the list in the design, but this guide asks for them):

- [ ] The load test ran on a separate database, with the numbers written down, on the
  reference host.
- [ ] The staging dumps are deleted, or the trial is over and you will delete them.

## The switch-over

Sequence from [V2_DESIGN.md §8](V2_DESIGN.md#8-production-migration-v1--v2), with the commands
spelled out. All commands **not run here**; rehearse them on staging first.

1. **Prepare v2 in production** next to v1, without sending it any traffic. Install it as in the
   [operator guide](OPERATIONS_V2.md#first-start), with the same `ADMIN_USER` and
   `ADMIN_PASSWORD_HASH` as on staging. v1 listens on `0.0.0.0:8000`, so give v2 a different
   `WEB_PORT` while both run. Start the database and run the migration, which the import needs:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml run --rm migrate
   ```

   **Stop here if this command fails.** Read its output. v1 is still intact, so there is nothing
   to undo: fix the cause, or roll back by restarting v1.

2. **Stop the v1 scheduler** (in v1's directory), so no new matches appear while you dump. The
   v1 web service keeps serving its now frozen feed:

   ```bash
   docker compose stop scheduler
   ```

3. **Take the final dump** of v1 (command in Step 1).
4. **Import** it, dry run first, then for real:

   ```bash
   deploy/import-v1.sh import backups/rssphaser-<final>.sql.gz admin --dry-run
   deploy/import-v1.sh import backups/rssphaser-<final>.sql.gz admin
   ```

5. **Start only the v2 web service and check the legacy feed.** This is the gate. v2's scheduler
   stays stopped, so v2 adds no new items. (The design lists "start v2" as one step; starting
   `web` first is a refinement.)

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml up -d web
   curl http://127.0.0.1:<WEB_PORT>/readyz
   curl -fsS https://<v1 address>/feed.xml | grep -o '<guid[^>]*>[^<]*</guid>' | sort > v1-guids.txt
   curl -fsS http://127.0.0.1:<WEB_PORT>/feed.xml | grep -o '<guid[^>]*>[^<]*</guid>' | sort > v2-guids.txt
   comm -3 v1-guids.txt v2-guids.txt    # must print nothing
   ```

   - `comm -3` shows guids that only one side has. It **must print nothing**.
   - **Stop here if it prints anything.** Do not start the scheduler and do not switch the proxy.
     Find out why, or roll back by restarting v1 (the v1 scheduler was only stopped).

6. **Start the rest of v2** (the scheduler), and check it is up:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml up -d
   curl http://127.0.0.1:<WEB_PORT>/readyz
   ```

7. **Switch the reverse proxy** to v2: point the `upstream` of your nginx configuration (see
   [deploy/nginx.example.conf](../deploy/nginx.example.conf)) at the v2 port, test the
   configuration and reload nginx. Set `PUBLIC_BASE_URL` to the public address first.
8. **Watch Slack for duplicates.** The legacy `/feed.xml` keeps the v1 item identifiers, so
   Slack should not repost old items.
9. **Stop the rest of v1** but keep it intact (do not use `down -v`): the v1 stack stays stopped
   for a **30-day rollback window**, then is archived (the design's plan).

The v1 paths keep working (see [After the switch-over](#after-the-switch-over)).

## Rollback

Steps (from the design; **not run here**):

1. Stop v2: `docker compose --env-file .env.v2 -f compose.v2.yml stop web scheduler`.
2. Point the reverse proxy back at v1 and reload it.
3. Start v1 again in its directory: `docker compose up -d`.

**Anything created in v2 after the switch-over is lost on rollback**: users, sources, wordlists,
read marks, feed links. v1 did not poll while v2 ran; after the restart it fetches what the
feeds still offer. How Slack reacts to that is **not verified**: watch it.

Rehearse this on staging before the switch-over, and write down how long it took.

## After the switch-over

### The 7-day watch

- Watch the alert emails, `/admin/health/` and Slack every day for 7 days.
- Keep `compare_v1` in mind only if you still have v1 data to compare against; after the switch
  v1 no longer polls.

### Old v1 paths

- `/login`, `/logout`, `/sources` and `/keywords` answer with a `302` redirect to their v2
  pages. `/logout` goes to the sign-out confirmation page and **never signs out on a plain
  GET**. `/healthz` and `/feed.xml` keep working. (Read from `rssphaser/legacy_v1/urls.py` and
  `views.py`; the sign-in redirect carries the `?next=` part.)

### Move Slack to a token feed link

The `/feed.xml` address has no secret in it. A **feed link** has one.

1. Sign in as the administrator and open **Feed links** (`/settings/feeds/`). Create a link for
   your personal workspace and copy the address at once: it is shown once. It looks like
   `https://<your site>/f/<token>/rss.xml`.
2. Give that address to Slack in place of `/feed.xml`. Try it in a test channel first. Both
   feeds use the same builder and the same item identifiers, but how Slack decides what is new
   when the address changes is **not verified**.
3. When Slack works with the link, switch `/feed.xml` off: in the admin open **Instance
   settings**, group "Features", and clear the **legacy feed user**. The address then answers
   `404`. Do this only after the 7-day watch.

## The release images

- Nothing is tagged or published yet, and `compose.v2.yml` builds the image from source
  (`rssphaser-v2:local`); it does not pull a published image.
- `.github/workflows/release.yml` runs **only on `v2.*` tags**. It builds for `amd64` and `arm64`
  with an SBOM (software bill of materials) and provenance, and pushes to the GitHub container
  registry.
- The `latest` tag goes only to tags **without a `-`**: `v2.0.0-rc1` never becomes `latest`.
- A patch tag for an older line (for example `v2.0.5`) pushed **after** a newer release (such as
  `v2.1.0`) moves `latest` backwards. Push tags in version order.
- Third-party GitHub actions are pinned by commit, except `actions/checkout@v4`.
- The image carries `/app/THIRD_PARTY_NOTICES.txt`, made by `deploy/third_party_notices.py`.
- CI scans the image with Trivy: a CRITICAL finding that has a fix fails the job.
