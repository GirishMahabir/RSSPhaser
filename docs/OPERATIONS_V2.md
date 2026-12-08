# Operating RSSPhaser v2

This guide is for the person who runs the server. The guide for the people who manage users
inside the site is the [administrator guide](ADMIN_GUIDE.md). The v1 (Flask) stack has its own
guide: [OPERATIONS_V1.md](OPERATIONS_V1.md). Moving a v1 installation to v2 (import, staging trial,
switch-over, rollback) is in [UPGRADING_FROM_V1.md](UPGRADING_FROM_V1.md).

## How to read the commands

- Every Docker command here is marked **not run here**: the container where this guide was
  written had no Docker daemon. Rehearse them on a staging copy first.
- Commands marked **run here** were run while writing, and the result is stated.
- Where something could not be confirmed, the text says **not verified**.
- Every command is run from the directory that holds `compose.v2.yml` and `.env.v2`.
- Words in short: compose is Docker Compose; TLS is Transport Layer Security (the "S" in
  HTTPS); SMTP is the Simple Mail Transfer Protocol (outgoing email).

## Requirements

- A host with Docker and the Docker Compose plugin (`docker compose`).
- A domain name for the site and a TLS certificate for it (for example from Let's Encrypt).
- A reverse proxy in front of the site that ends TLS. An nginx example is in
  [deploy/nginx.example.conf](../deploy/nginx.example.conf).
- An SMTP account, if you want invitations, password resets and alerts by email. Without one the
  site still works (see [Email](#email)).
- Outbound internet access from the host: the scheduler fetches the feeds that users subscribe
  to.

## The services

`compose.v2.yml` defines these services (project name `rssphaser-v2`):

| Service | What it does | Memory limit |
|---|---|---|
| `db` | MariaDB 11.4; data in the `db_data` volume | 1 GB |
| `migrate` | Runs `python manage.py migrate --noinput`, then `bootstrap_admin`, then stops | 256 MB |
| `web` | The site (gunicorn, port 8000 inside the container) | 512 MB |
| `scheduler` | Polls sources, writes a heartbeat, sends alerts, deletes old data | 512 MB |
| `backup` | Database dumps; only runs with the `backup` profile | 256 MB |

- `web` and `scheduler` wait until `migrate` has finished successfully.
- Run exactly one `scheduler`. A database lease keeps a second one from polling, but there is
  nothing to gain from two.
- The scheduler's jobs: a poll check every 30 seconds, a heartbeat every 60 seconds, the alert
  check every 5 minutes, and a daily clean-up at 03:15 UTC (old inbox items, articles,
  events, audit entries, expired sessions).

## First start

1. Copy the settings file and edit it:

   ```bash
   cp .env.v2.example .env.v2
   ```

   Not run here. [.env.v2.example](../.env.v2.example) has one comment per variable.
2. Set at least `SECRET_KEY`, `PUBLIC_BASE_URL`, `DB_PASSWORD` and the first administrator
   (`ADMIN_USER`, one of `ADMIN_PASSWORD`, `ADMIN_PASSWORD_FILE` or
   `ADMIN_PASSWORD_HASH`), and `ADMIN_EMAIL`. The bootstrap accepts an empty
   `ADMIN_EMAIL`, but it is recommended: alerts and password reset need an email address on the
   account.
   - Start-up refuses the example `SECRET_KEY`, the example `DB_PASSWORD` and the example
     administrator password.
   - `SECRET_KEY` must be at least 50 characters. Generate one with
     `python -c "import secrets; print(secrets.token_urlsafe(50))"`.
   - The first start initializes the database volume with the `DB_PASSWORD` it sees. Changing
     the variable later does not change the database password.
3. Start everything:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml up -d --build
   ```

   Not run here.
4. Check that it is up (the site listens on `127.0.0.1:8000` by default):

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml ps
   curl http://127.0.0.1:8000/readyz
   ```

   Not run here. `/readyz` answers `ready` when the database answers and no migration is
   pending, and `503` otherwise. `/healthz` answers `ok` whenever the web process runs.
5. Sign in at your site address with the first administrator and **set up the second factor
   straight away** (see [Second factor for administrators](#second-factor-for-administrators)).
6. Remove the bootstrap variables from `.env.v2` (see the next section).
7. Start the backups (see [Backups](#backups)) and send yourself a test email (see
   [Email](#email)).

## Remove the bootstrap variables after the first start

- `ADMIN_USER`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `ADMIN_PASSWORD_FILE`, `ADMIN_PASSWORD_HASH`
  and `ADMIN_PASSWORD_HASH_FILE` are used only to create the first administrator.
- `bootstrap_admin` runs inside the `migrate` service each time you run `up`. It changes nothing
  when an administrator (a superuser) already exists, so leaving the variables in place does no
  harm to the data, but it leaves the password in a file on disk.
- `compose.v2.yml` sets these variables to empty for `web` and `scheduler`, so the running site
  cannot read them. Only `migrate` sees them.
- After the first start: delete those lines from `.env.v2`. Later starts print
  "Administrator already exists" or "ADMIN_USER not set" from `migrate`, which is fine.

## Reverse proxy and TLS

- The `web` service is published on `${WEB_BIND:-127.0.0.1}:${WEB_PORT:-8000}`. The default
  keeps it reachable from the host only; the reverse proxy forwards to it. Do not set
  `WEB_BIND=0.0.0.0` unless you have a firewall and know why. v1 listens on `0.0.0.0:8000`, so
  run both stacks on one host only with a different `WEB_PORT`.
- The site does not serve HTTPS itself. The reverse proxy ends TLS and talks plain HTTP to
  `web`.
- Use [deploy/nginx.example.conf](../deploy/nginx.example.conf). It:
  - redirects port 80 to HTTPS;
  - forwards `Host` and `X-Forwarded-Proto`;
  - **appends** to `X-Forwarded-For` (`$proxy_add_x_forwarded_for`);
  - limits request bodies to 2 MB (`client_max_body_size 2m`);
  - answers with the static page [deploy/maintenance.html](../deploy/maintenance.html) and status
    503 while `web` is down.
- `nginx -t` on the example: **run here** against nginx 1.24.0. The configuration syntax is ok.
  The sandbox has no IPv6, so the full test passed only after the two `listen [::]` lines were
  removed from a copy. A stand-in program in place of the site confirmed that the proxy
  forwards `Host`, `X-Forwarded-Proto` and an appended `X-Forwarded-For` (a forged
  `X-Forwarded-For: 6.6.6.6` arrived as `6.6.6.6, <client address>`), refuses a 3 MB body with
  413 and answers 503 with `Retry-After: 120` and the maintenance page when the upstream is
  down. It was not tested with a real certificate or the real site.

### Client addresses and `TRUST_PROXY_HEADERS`

- The audit log, RSSPhaser's throttles and the sign-in library's rate limits and session list
  all need the client's address. They use the same rule, described next
  (`AccountAdapter.get_client_ip` hands it to the sign-in library).
- With `TRUST_PROXY_HEADERS` on (the default), the client address is the **right-most** entry of
  `X-Forwarded-For`, which your proxy appended. Everything to its left is written by the client
  and is ignored. If that entry is not a valid IP address, the connection's own address is
  used. The setting also makes the site trust `X-Forwarded-Proto` to learn that the request used
  HTTPS.
- **Turn it off (`TRUST_PROXY_HEADERS=0`) when no reverse proxy sits in front.** Otherwise any
  client could put a forged address in the header and pick the address that the audit log and
  throttles record.
- Keep it on when a proxy sits in front, and make sure that proxy appends to the header instead
  of overwriting or passing it unchanged.

### `PUBLIC_BASE_URL`, hosts and CSRF origins

- `PUBLIC_BASE_URL` is the address users type, with the scheme (for example
  `https://rssphaser.example.org`). It may not hold a user name, a query or a fragment.
- It is used for:
  - the allowed host name (plus `localhost`, `127.0.0.1` and anything in `ALLOWED_HOSTS_EXTRA`);
  - the one trusted origin for form posts, `CSRF_TRUSTED_ORIGINS`. It is built from
    `PUBLIC_BASE_URL`; there is no separate setting, so a form posted from any other origin is
    refused;
  - every link in an email (invitation, password reset, email confirmation, alerts). These are
    never built from the request's `Host` header, so a forged `Host` cannot redirect them.
- With an `https://` address the session and CSRF cookies are marked secure and the site sends
  an HSTS (HTTP Strict Transport Security) header of one year (`SECURE_HSTS_SECONDS`, default
  31536000). After a browser has seen it, that browser will not use plain HTTP for the site for a
  year: set `SECURE_HSTS_SECONDS=0` while you are still testing.
- If you reach the site through a second name, add it to `ALLOWED_HOSTS_EXTRA`. That does not
  add a trusted form origin.

## Email

- Set `EMAIL_HOST` (and, as your provider needs, `EMAIL_PORT`, `EMAIL_HOST_USER`,
  `EMAIL_HOST_PASSWORD` or `EMAIL_HOST_PASSWORD_FILE`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`) and
  `DEFAULT_FROM_EMAIL`. Any SMTP provider works. The default is port 587 with TLS started after
  connecting (`EMAIL_USE_TLS` on, `EMAIL_USE_SSL` off).
- `compose.v2.yml` mounts no secret files. A `*_FILE` variable names a path **inside** the
  container, so use the plain variable or add the mount yourself.
- Without `EMAIL_HOST`:
  - invitations are not emailed; the administrator is shown a link once to pass on by hand;
  - alerts are only written to the log (see [Alerts](#alerts));
  - the admin health page says "Email is not configured."
- Check it: in the admin, open **Instance settings**, select the row, choose the action "Send a
  test email to myself" (your account needs an email address). The result says whether the
  message was sent; when it was not, the reason (the mail server's error) is in the `web` log.
  (Behaviour read in `rssphaser/core/admin.py`, `rssphaser/core/email_check.py` and
  `rssphaser/core/mail.py`; the action is covered by tests, not run against a real server.)
- Every email the application itself sends (invitations, alerts, the test email) goes through
  `rssphaser/core/mail.py`: the default mailer, a subject that starts with `[RSSPhaser] `, and
  links built from `PUBLIC_BASE_URL`. A failed send is logged as a warning with the error.
- Mail from a new sender is judged by DNS (Domain Name System) records on your domain. These are
  set at your DNS host, not in RSSPhaser, and the examples are **not verified** against a real
  provider (planned for before the first release):
  - **SPF** (Sender Policy Framework) lists the servers allowed to send for the domain. Example
    TXT record on `example.org`: `v=spf1 include:_spf.mail.example.net -all`, with the include
    your provider tells you.
  - **DKIM** (DomainKeys Identified Mail) signs each message. The provider gives you a key to
    publish, for example as a TXT record named `selector1._domainkey.example.org`.
  - **DMARC** (Domain-based Message Authentication, Reporting and Conformance) says what to do
    with mail that fails SPF and DKIM. Example TXT record on `_dmarc.example.org`:
    `v=DMARC1; p=none; rua=mailto:dmarc-reports@example.org`. Start with `p=none` to receive
    reports, then tighten to `quarantine` or `reject`.
  - Use a `DEFAULT_FROM_EMAIL` on the domain that carries these records.

## Backups

What is backed up: the database (all accounts, workspaces, subscriptions, articles, audit log).
The settings file `.env.v2` and your TLS certificates are **not** included: keep copies yourself.
Nothing else needs a backup: the containers hold no other data.
A dump holds every user's data, including each user's authenticator-app secret in the clear (see the
[threat model](security/threat-model.md#remaining-risks)): keep dumps and copies of them as private as the database.

### How it works

- Source: [deploy/backup.sh](../deploy/backup.sh), run by the `backup` service of the `backup`
  profile. Start it once and leave it running:

  ```bash
  docker compose --env-file .env.v2 -f compose.v2.yml --profile backup up -d backup
  ```

  Not run here.
- It takes one dump when it starts, then one every day at **02:15 UTC**. Take one on demand
  with:

  ```bash
  docker compose --env-file .env.v2 -f compose.v2.yml --profile backup run --rm backup once
  ```

  Not run here. (The project's continuous integration (CI) job runs this command in its
  `compose-smoke` job; that is not a run in this container.)
- Files go into the `backups` volume (`/backups` in the container):
  - `rssphaser-<YYYYMMDDTHHMMSSZ>.sql.gz`: one dump, compressed, taken with
    `mariadb-dump --single-transaction --routines`, so the site keeps working during a backup.
  - Dumps are mode 0600 (readable only by the owner), because they hold every user's data.
  - The newest **14** dumps are kept; older ones are deleted after each successful backup.
    That is 14 days only if every day succeeds. A manual `backup once` run counts toward the
    14 like any other dump (the script keeps the newest 14 files of any origin).
  - `last-success` and `last-failure`: one line each, `<UTC time> <reason>` (reasons:
    `wrote <file name>` or `mariadb-dump failed`). They are mode 0644, so the `web` and
    `scheduler` containers can read them, and are never deleted. Compare the two times to
    learn how the last run went.
  - A `.partial` file is a dump that was cut off. It is never a valid backup and is removed at
    the next start of the script.
- `web` and `scheduler` mount the `backups` volume read-only at `/backups`. They watch the
  status files only when you set `BACKUP_STATUS_DIR=/backups` in `.env.v2` (empty by default,
  because you may not use the backup service). Then the health page, the alerts and the
  backup metrics come from those two files. If no backup has been recorded one hour after the
  volume's directory last changed (for a new volume, when it was created), the health page says
  so and an alert is sent.

### Copy backups off the host

A backup on the same disk does not survive the loss of that disk. The volume's files can only
be read as the container's user (the dumps are 0600). Two ways to read them, **not run here**:

```bash
# List the files
docker compose --env-file .env.v2 -f compose.v2.yml --profile backup run --rm --entrypoint ls backup -l /backups

# Copy one dump to the host (-T: no terminal, so the binary data is not changed)
docker compose --env-file .env.v2 -f compose.v2.yml --profile backup run --rm -T --entrypoint cat backup /backups/rssphaser-<time>.sql.gz > rssphaser-<time>.sql.gz
```

The `ls` form is the one the CI job uses. The `cat` form is **not verified**. Also keep `.env.v2`
somewhere safe: without `SECRET_KEY` the old sessions and links are lost, though the data is
not.

### Check a dump

```bash
gunzip -t rssphaser-<time>.sql.gz   # no output means the file is intact
```

Not run here against a real dump. The CI job runs the same test inside the backup container.

### Rehearse a restore (never on the live stack)

A restore into the running stack overwrites production data. Rehearse into a **separate compose
project** first; its different project name gives it its own `db_data` volume. This follows the
v1 guide's rehearsal ([OPERATIONS_V1.md](OPERATIONS_V1.md#rehearse-a-restore-never-on-the-live-stack)).
All commands **not run here**.

1. Start only the database of a throw-away project. It needs the same `.env.v2`:

   ```bash
   docker compose -p rssphaser-restore-test --env-file .env.v2 -f compose.v2.yml up -d --wait db
   ```

2. Load the dump into it. The dump has no `CREATE DATABASE` line, so it goes into the database
   that the container created from `DB_NAME`. The database user and password are inside the
   container as `MARIADB_USER` and `MARIADB_PASSWORD`, so nothing is typed on the host:

   ```bash
   gunzip -c rssphaser-<time>.sql.gz \
     | docker compose -p rssphaser-restore-test --env-file .env.v2 -f compose.v2.yml exec -T db \
       sh -c 'export MYSQL_PWD="$MARIADB_PASSWORD"; exec mariadb -u"$MARIADB_USER" "$MARIADB_DATABASE"'
   ```

3. Compare row counts with production (both commands only read). They should match, apart from
   rows that changed since the dump:

   ```bash
   docker compose -p rssphaser-restore-test --env-file .env.v2 -f compose.v2.yml exec -T db \
     sh -c 'export MYSQL_PWD="$MARIADB_PASSWORD"; exec mariadb -u"$MARIADB_USER" -e "SELECT COUNT(*) FROM accounts_user" "$MARIADB_DATABASE"'
   docker compose --env-file .env.v2 -f compose.v2.yml exec -T db \
     sh -c 'export MYSQL_PWD="$MARIADB_PASSWORD"; exec mariadb -u"$MARIADB_USER" -e "SELECT COUNT(*) FROM accounts_user" "$MARIADB_DATABASE"'
   ```

   Repeat with `articles_inboxitem` or any other table you care about.
4. Remove the rehearsal and its volume:

   ```bash
   docker compose -p rssphaser-restore-test --env-file .env.v2 -f compose.v2.yml down -v
   ```

   Use the `-p rssphaser-restore-test` name exactly. `down -v` without `-p` would delete the
   **live** volumes.

### Restore for real

Only after a successful rehearsal. All commands **not run here**.

1. Tell users there will be a short outage. Stop the services that write to the database:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml stop web scheduler
   docker compose --env-file .env.v2 -f compose.v2.yml --profile backup stop backup
   ```

   The `backup` service is part of the `backup` profile, so the profile flag is needed to name
   it. Stopping it keeps the scheduled 02:15 UTC dump from running during the restore and
   counting a half-loaded database as a backup.

2. Take one more backup first if the database still works
   (`... --profile backup run --rm backup once`), so the current state is not lost.
3. Load the dump into the live database, as in rehearsal step 2 but without `-p`. The
   dump drops and recreates each table before loading it: the installed `mariadb-dump --help`
   lists `--add-drop-table` among the options that are on by default (`--opt`), which was
   checked here; a real restore was not run.
4. Start the services again. `migrate` runs first and brings the tables up to date if the dump
   was older than the code:

   ```bash
   docker compose --env-file .env.v2 -f compose.v2.yml --profile backup up -d
   ```

   The profile flag starts `backup` again; without it only the other services start.
5. Open `/admin/health/` and check the scheduler, then sign in and look at an inbox.
6. A restore puts back the old data, including feed links that were revoked after the dump.
   Revoke them again if needed.

If the whole host is lost: install Docker, restore `.env.v2`, run `up -d db`, load the dump as
above, then `up -d`. A fresh database volume must be initialized with the same `DB_PASSWORD`
as in `.env.v2`.

## Upgrades

1. Read [CHANGELOG.md](../CHANGELOG.md) for what changed.
2. Take a backup (`... --profile backup run --rm backup once`) and check the dump.
3. Pull and rebuild (not run here):

   ```bash
   git pull
   docker compose --env-file .env.v2 -f compose.v2.yml up -d --build
   ```

4. What happens: the images are rebuilt, `migrate` runs the database migrations to completion
   first, and only then do `web` and `scheduler` start from the new image. While `web` restarts,
   the proxy shows the maintenance page.
5. Check `/readyz`, then `/admin/health/`.
6. Rolling back after a migration changed the schema is not simply "check out the old code":
   restore the backup taken in step 2.

The base images are pinned by digest (see [Hardened containers](#hardened-containers)). A
rebuild therefore uses the same base image until someone updates the digest.

## Hardened containers

`web`, `scheduler`, `migrate` and `backup` are started with these settings from
`compose.v2.yml`:

- **Read-only root file system.** Nothing in the container can write to its own file system.
  A command such as `docker compose exec web touch /somewhere` fails; anything that
  needs to write must use `/tmp` or a volume.
- **Writable space.** Only `/tmp`, a tmpfs (memory-backed file system) that is empty after
  every restart, and the named volumes:
  - `db_data` (the database; read and written by `db` only);
  - `backups` (written by `backup`; read-only in `web` and `scheduler`).
  gunicorn keeps its worker heartbeat files in `/dev/shm` (`--worker-tmp-dir`); Docker's
  default `/dev/shm` is writable. The container smoke test in CI covers this; **not verified
  here**.
- **`no-new-privileges`.** A process cannot gain more rights than it started with.
- **All Linux capabilities dropped** for the four application services. The database service
  keeps the default capabilities because MariaDB needs them to start and then drop privileges;
  it still has `no-new-privileges`.
- **Process limit** of 256 per application container, and the memory limits in the table above.
  A container that goes over its memory limit is stopped by Docker and restarted
  (`restart: unless-stopped` on `web`, `scheduler`, `db`, `backup`; `migrate` does not restart).
  If `web` or `scheduler` restarts repeatedly, look at `docker compose ... logs` for memory
  kills.
- **Run as a normal user.** The application image runs as user ID 10001 with no login shell.
- **Images pinned by digest.** MariaDB in `compose.v2.yml` and the Python base image in
  `Dockerfile.v2` name an exact image digest. Dependabot updates the Dockerfile digest; the
  MariaDB digest in `compose.v2.yml` must be refreshed by hand (the comment in the file shows
  how). The digests were **not** checked against the registry here.
- The checks for these settings are in `rssphaser/core/tests/test_compose_hardening.py`
  (run in the project's tests, not a container run).

## Health, alerts and metrics

### The health page

- `/admin/health/` (administrators only, behind the second factor) shows:
  - the scheduler: running or not, last heartbeat, which process holds the lease, the last poll
    and the number of sources. The heartbeat counts as stale after **180 seconds** (or when
    there never was one). A "Polling" line says whether polling is overdue (below);
  - failing sources: every source with **5 or more** failed polls in a row, with the last error
    (the address is shown masked);
  - backups: whether they are working (failed, too old or never ran), and the last success
    and last failure from the status files;
  - whether email is configured.
- The same report (`rssphaser/core/health.py`) decides what counts as a problem and feeds the
  alerts and the metrics, so the three always agree.

### Alerts

- Three kinds, checked every 5 minutes by the scheduler:
  - **Polling stalled**: the heartbeat is stale, or polling is overdue: no source has been
    polled for more than twice the polling interval while enabled subscriptions exist (with no
    poll ever recorded, the oldest enabled subscription's age is used).
  - **Source failing**: a source failed 5 polls in a row.
  - **Backup failed**: backups are watched (`BACKUP_STATUS_DIR` is set) and the last backup
    failed, or the last success is older than **48 hours**, or no success has ever been recorded
    **one hour** after the status directory last changed (a backup service that never starts or
    crashes before its first dump).
- For each alert: one email when it is raised, a reminder every 24 hours while it lasts, and one
  email when it is resolved. An alert that goes away and comes back starts over.
- Recipients: every active superuser with an email address, in the blind copy field so they do
  not see each other's addresses.
- With no email configured (or no such recipient), the scheduler logs a warning and the alert
  state is still updated. An alert raised while email was off counts as already
  raised, so turning email on later does not send a backlog; at most you get a reminder 24
  hours after the alert was raised, if it is still current, and the "resolved" email when it
  goes away.
- If an email cannot be sent, it is retried at the next check.
- **A dead scheduler cannot send email.** The alerts run inside the scheduler process, so if it
  stops, the "polling stalled" email is never sent. Add a check from outside:
  - container monitoring that alerts when the `scheduler` container is stopped or restarting
    (`docker compose ... ps`, or your monitoring tool);
  - an external check of `/readyz` or `/healthz` (these watch `web`, not the scheduler);
  - the health page, or `/metrics` (below): alert when
    `rssphaser_scheduler_heartbeat_age_seconds` is above 180 or the metric is missing.

### Metrics

- `/metrics` exists only when `METRICS_TOKEN` (or `METRICS_TOKEN_FILE`) is set. Without it,
  every request to `/metrics` gets the normal "page not found" (404), so the page cannot be
  detected. Without a valid token, wrong tokens, any method and a missing header get the same 404. With a
  valid token, only GET and HEAD are served; other methods get 405.
- Callers send `Authorization: Bearer <token>`. Use a long random token.
- The values (read from the database at each scrape): `rssphaser_sources_total`,
  `rssphaser_sources_failing`, `rssphaser_inbox_items_total`, `rssphaser_users_active_total`,
  `rssphaser_scheduler_heartbeat_age_seconds`, `rssphaser_last_poll_age_seconds`,
  `rssphaser_backup_last_success_age_seconds`, and two flags that are 1 when the problem
  exists and 0 otherwise: `rssphaser_polling_overdue` and `rssphaser_backup_failing`. A value
  that is unknown (never polled, no heartbeat, backups not set up) is left out instead of shown
  as 0; `rssphaser_backup_failing` is left out when backups are not watched.
- **Scrape every 60 seconds or less often.** Each scrape counts every row of the inbox table
  (`rssphaser_inbox_items_total`), which costs time on a large database. The alerts run every
  5 minutes, so a faster scrape gains little.
- Example Prometheus scrape job (**not run here**):

  ```yaml
  scrape_configs:
    - job_name: rssphaser
      scheme: https
      metrics_path: /metrics
      authorization:
        type: Bearer
        credentials_file: /etc/prometheus/rssphaser-metrics-token
      static_configs:
        - targets: ["rssphaser.example.org"]
  ```

  The token file holds the same value as `METRICS_TOKEN` and nothing else.
- Example alert rule (**not run here**):

  ```yaml
  groups:
    - name: rssphaser
      rules:
        - alert: RssphaserSchedulerDown
          expr: rssphaser_scheduler_heartbeat_age_seconds > 180 or absent(rssphaser_scheduler_heartbeat_age_seconds)
          for: 5m
  ```

- Optional: restrict `/metrics` to the Prometheus host in the proxy (a commented block in the
  nginx example).

### Logs

- Logs go to the container's standard output as one JSON object per line (`LOG_FORMAT=text`
  for a human-friendly format; `LOG_LEVEL` sets the level, default INFO). Read them with
  `docker compose --env-file .env.v2 -f compose.v2.yml logs web` (not run here).
- Each web request has an `X-Request-ID`; the same value is in the log lines of that request.
- gunicorn's own lines (the access log and its start-up and error messages) are **plain text,
  not JSON**, so the standard output mixes the two. Each access line ends with the request's
  `X-Request-ID`, so you can find the application's JSON lines for it (`request_id`).
- Secrets that sit in a URL path are hidden in the application log and in gunicorn's access
  log: feed tokens (`/f/<token>/`), password-reset and invitation keys
  (`/accounts/password/reset/key/<key>/`) and email-confirmation keys
  (`/accounts/confirm-email/<key>/`). **Your reverse proxy's own access log is not covered**:
  nginx writes the same paths, so restrict who can read it.

## Second factor for administrators

- Every user with the "staff" flag (all administrators) must use a second factor: a code from
  an authenticator app (TOTP, time-based one-time password) plus 10 recovery codes. Until the
  administrator has set one up, every page except sign-out and the probes sends them to the
  set-up page. The instance setting "Require second factor" extends the rule to every user.
- Set-up is **first come, first served**: whoever knows the password before a second factor
  exists can enrol one, and from then on the codes belong to them. So:
  - set up the second factor **at the first sign-in**, before anything else;
  - for the first administrator, do this before you hand the address to anyone;
  - when you invite another administrator, tell them to set theirs up as soon as they have chosen
    their password.
- A user who loses the app is reset by an administrator who deletes their authenticators in the
  admin (see the [administrator guide](ADMIN_GUIDE.md#second-factor-resets)).
- If the only administrator loses their second factor, no one can use the admin to reset it.
  Reset it from the server instead, with the `reset_second_factor` command (the user's name
  may be written in any case):

  ```bash
  docker compose --env-file .env.v2 -f compose.v2.yml exec web python manage.py reset_second_factor <username>
  ```

  Not run here (Docker). The command itself runs in the project's tests (`call_command`). It
  removes the user's app and recovery codes, writes one `second_factor_removed` audit entry for
  each (with no actor, because nobody was signed in, and `via` set to "reset_second_factor
  command"), and says so if the user had none. The user is then sent to set up a new second
  factor at the next sign-in, so do it from the address you trust: whoever signs in next with
  the password can enrol the new one.

## Limits to know about

- **No outbound HTTP proxy in v2.0.** The scheduler connects straight to the feed hosts; proxy
  variables in the environment are ignored. A host that can reach the internet only through a
  proxy cannot poll.
- **Feed addresses with credentials are not supported.** A user name and password written into
  the address (`https://user:pass@host/feed`) are dropped and never sent.
- **DNS lookups are outside the 60-second fetch deadline.** One fetch (all redirects, retries
  and reads) has a deadline of 60 seconds, but looking up a host name cannot be interrupted, so
  a slow resolver can make a poll take longer.
- **Host-specific NAT64 prefixes are not detected.** The server refuses to fetch from private,
  loopback and similar addresses, including the well-known NAT64 prefixes (`64:ff9b::/96` and
  `64:ff9b:1::/48`). A network that uses its own NAT64 prefix (a method that maps IPv4
  addresses into IPv6) is not recognised, so the address check cannot see the IPv4 address
  inside it. Do not run the scheduler on such a network without other controls.
- **One scheduler.** Run one `scheduler` container.
- Quotas, retention and polling intervals are set in the admin's instance settings (see the
  [administrator guide](ADMIN_GUIDE.md#instance-settings)).

## Where to look when something is wrong

| Symptom | First look |
|---|---|
| Site shows the maintenance page | `docker compose ... ps`; `logs web`; `logs migrate` (a failed migration keeps `web` from starting) |
| Everyone gets "403 CSRF" on forms | `PUBLIC_BASE_URL` does not match the address in the browser, or the proxy does not send `Host` and `X-Forwarded-Proto` |
| Audit log shows the proxy's address for every user | `TRUST_PROXY_HEADERS` is off while a proxy is in front, or the proxy does not append `X-Forwarded-For` |
| Audit log shows forged addresses | `TRUST_PROXY_HEADERS` is on with no proxy in front |
| No emails | `/admin/health/` ("Email is not configured"), then the test-email action, then `logs scheduler` |
| Nothing new in inboxes | `/admin/health/`: scheduler heartbeat, failing sources |
| Start-up refuses with "example value" | `SECRET_KEY`, `DB_PASSWORD` or the administrator password is still the example |

All lines in this table are guidance, not commands; the commands in it are not run here.
