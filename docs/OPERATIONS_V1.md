# Operating RSSPhaser v1: backups, restore and production checks

This guide covers the v1 (Flask) stack defined in `docker-compose.yml`. Run every
command from the directory that holds `docker-compose.yml` and `.env` on the v1 host.

## Before you start

- The MariaDB parts of these commands (password through `MYSQL_PWD`, dump, integrity
  check, restore and row count) were run against MariaDB 10.11. The `docker compose`
  wrappers and the cron line were **not executed** (no Docker daemon was available
  while writing). Rehearse them on a staging copy before relying on them in production.
- Confirm the dump tool exists in the database container:
  `docker compose exec db mariadb-dump --version`
- Never paste the contents of `.env` into tickets, chats or logs.

## Back up the database

```bash
mkdir -p backups
docker compose exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb-dump --single-transaction --routines --databases "$MARIADB_DATABASE" -uroot' \
  | gzip > "backups/rssphaser-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
```

- The single quotes make `$MARIADB_DATABASE` and `$MARIADB_ROOT_PASSWORD` expand
  **inside** the database container, so the password never enters the host's shell
  history.
- The password reaches the MariaDB tools through the `MYSQL_PWD` environment variable,
  not a `-p` argument, so it does not appear in the process list that other users of
  the host can read.
- `--single-transaction` takes a consistent snapshot without locking the tables, so
  polling and the feed keep working during the backup.

### Check a backup

```bash
gunzip -t backups/<file>.sql.gz                                  # no output means intact
gunzip -c backups/<file>.sql.gz | grep -c 'INSERT INTO `matches`'   # non-zero once matches exist
```

### Nightly backups, 14 copies kept

Crontab line (adjust the path):

```
15 2 * * * cd /path/to/RSSPhaser && mkdir -p backups && docker compose exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb-dump --single-transaction --routines --databases "$MARIADB_DATABASE" -uroot' | gzip > "backups/rssphaser-$(date -u +\%Y\%m\%dT\%H\%M\%SZ).sql.gz" && find backups -name 'rssphaser-*.sql.gz' -mtime +14 -delete
```

In a crontab, `%` must be written as `\%`, as above. Copy backups off the host as
well; a backup on the same disk does not survive the loss of that disk.

## Rehearse a restore (never on the live stack)

A restore into the running stack would overwrite production data. Rehearse into a
separate compose project instead; its different project name gives it its own volume.

```bash
docker compose -p rssphaser-restore-test up -d --wait db
gunzip -c backups/<file>.sql.gz \
  | docker compose -p rssphaser-restore-test exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb -uroot'
```

Compare row counts between the rehearsal and production (both commands only read):

```bash
docker compose -p rssphaser-restore-test exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb -uroot -e "SELECT COUNT(*) FROM matches" "$MARIADB_DATABASE"'
docker compose exec -T db sh -c 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb -uroot -e "SELECT COUNT(*) FROM matches" "$MARIADB_DATABASE"'
```

Remove the rehearsal stack and its volume afterwards:

```bash
docker compose -p rssphaser-restore-test down -v
```

## Deploy the recurring-poll fix

Before the commit "Fix recurring poll job being added paused at scheduler start", the
recurring poll job was added paused: polling ran once when the scheduler started, then
stopped until the interval was changed in the interface. To deploy the fix:

```bash
git pull
docker compose up -d --build scheduler
```

Only the `scheduler` service needs rebuilding; the `app` service never runs the poller
and can be rebuilt at a convenient time. Verify that polls now recur:

```bash
docker compose logs --since 1h scheduler | grep "Poll cycle starting."
```

Expected: one line at start-up, then one line per poll interval (15 minutes by
default).

## Production checks (improvement plan, Phase 0)

### 0.1 Polling cadence

Before the fix, the command above shows only one `Poll cycle starting.` line after
each scheduler restart. The dashboard's "Last poll" column tells the same story.

### 0.3 Example secrets still in use

```bash
grep -c -F -x -f <(grep -E '^(SECRET_KEY|ADMIN_PASSWORD_HASH|DB_PASSWORD|DB_ROOT_PASSWORD)=' .env.example) .env
```

- Expected: `0`. The command prints a count, never the values.
- A missing `DB_PASSWORD` or `DB_ROOT_PASSWORD` line also means an example value is in
  use, because `docker-compose.yml` then falls back to its built-in defaults.
- A known `SECRET_KEY` lets anyone forge an administrator session. Changing it signs
  the administrator out once.

### 0.4 Port 8000 reachable without the reverse proxy

```bash
docker compose port app 8000
```

- `0.0.0.0:8000` means the app listens on every network interface.
- If the reverse proxy runs on the same host, change the `ports` entry of the `app`
  service to `"127.0.0.1:8000:8000"` and run `docker compose up -d app`.
- From another machine, `curl --max-time 5 http://<server-address>:8000/healthz` must
  then fail, while the site still works through the proxy.
