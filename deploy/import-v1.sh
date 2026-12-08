#!/bin/bash
# Move a v1 production database dump into v2.
#
#   import-v1.sh <dump.sql|dump.sql.gz> <owner> [--dry-run]
#
# <owner> is the v2 user who receives the data (normally the bootstrapped administrator).
# --dry-run runs the whole import, prints the report and saves nothing.
#
# The dump is restored into a temporary database, rssphaser_v1_import, inside the compose "db"
# container; the "import_v1" command reads it from there and the database is dropped again on
# every exit path. v2 never connects to the live v1 database.
#
# Which stack to use comes from COMPOSE_FILE and ENV_FILE (defaults: compose.v2.yml and
# .env.v2), so CI and operators call the script the same way.
#
# The compose root password is random and never written down, so the two steps that need
# administrator rights (create/load the temporary database, grant read access to the app user)
# run inside the db container over its local socket: no password is passed anywhere.
#
# bash rather than plain sh: "pipefail" makes a failing gzip stop the restore.
set -euo pipefail

COMPOSE_FILE=${COMPOSE_FILE:-compose.v2.yml}
ENV_FILE=${ENV_FILE:-.env.v2}
V1_DATABASE=rssphaser_v1_import

usage() {
    echo "usage: import-v1.sh <dump.sql|dump.sql.gz> <owner> [--dry-run]" >&2
    exit 2
}

compose() {
    docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

# Run SQL as the database root user, through the container's local socket.
root_sql() {
    compose exec -T db mariadb -uroot -e "$1"
}

# The application's database user is configured on the db container; ask it instead of
# parsing the env file.
app_user() {
    compose exec -T db printenv MARIADB_USER
}

# Feed the dump into the temporary database. Dumps are often gzipped; the file is read here
# and piped in because the container cannot see the host's files.
restore_dump() {
    local dump=$1
    if [[ "$dump" == *.gz ]]; then
        gzip -dc "$dump" | compose exec -T db mariadb -uroot "$V1_DATABASE"
    else
        compose exec -T db mariadb -uroot "$V1_DATABASE" < "$dump"
    fi
}

# Runs on every exit path. The database-level grant outlives the database, so it is revoked
# first; "no such grant" (the script stopped before granting) is not an error.
cleanup() {
    root_sql "REVOKE SELECT ON \`$V1_DATABASE\`.* FROM '$APP_USER'@'%'" 2> /dev/null || true
    root_sql "DROP DATABASE IF EXISTS \`$V1_DATABASE\`"
}

run_import() {
    local owner=$1 dry_run=$2
    # --no-deps: the stack is already up. -T: no terminal in CI. V1_DB_NAME points the v1
    # alias at the temporary database; V1_DB_ENGINE stays unset (MariaDB).
    compose run --rm --no-deps -T -e V1_DB_NAME="$V1_DATABASE" \
        web python manage.py import_v1 --owner "$owner" ${dry_run:+"$dry_run"}
}

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then usage; fi
DUMP=$1
OWNER=$2
DRY_RUN=${3:-}
if [ -n "$DRY_RUN" ] && [ "$DRY_RUN" != "--dry-run" ]; then usage; fi
if [ ! -r "$DUMP" ]; then echo "cannot read $DUMP" >&2; exit 2; fi

APP_USER=$(app_user | tr -d '\r\n')

# CREATE (not IF NOT EXISTS) refuses to touch a database that is already there: it is not
# ours to drop. The trap is set only once the database is ours.
root_sql "CREATE DATABASE \`$V1_DATABASE\` CHARACTER SET utf8mb4"
trap cleanup EXIT

restore_dump "$DUMP"
root_sql "GRANT SELECT ON \`$V1_DATABASE\`.* TO '$APP_USER'@'%'"
run_import "$OWNER" "$DRY_RUN"
