#!/bin/bash
# Move a v1 production database dump into v2.
#
#   import-v1.sh <dump.sql|dump.sql.gz> <owner> [--dry-run]
#
# <owner> is the v2 user who receives the data (normally the bootstrapped administrator).
# --dry-run runs the whole import, prints the report and saves nothing.
#
# The dump is restored into a throwaway MariaDB container (compose service "v1db", database
# rssphaser_v1_import) with a random root password; the "import_v1" command reads it from
# there, and the container with its volume is removed on every exit path. The production "db"
# container is never touched and v2 never connects to the live v1 database.
#
# Which stack to use comes from COMPOSE_FILE and ENV_FILE (defaults: compose.v2.yml and
# .env.v2), so CI and operators call the script the same way.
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
    docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile v1import "$@"
}

# 48 hex characters from the kernel's random source (present on every Linux host, unlike
# openssl). Exported, not passed as an argument, so it never shows in a process list.
generate_password() {
    head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'
}

# A dump taken with "mariadb-dump --databases" (the documented v1 backup command) creates and
# selects the v1 database by its own name. Drop both statements so the tables land in
# rssphaser_v1_import whatever the dump was called; dumps without them pass through unchanged.
drop_database_statements() {
    sed -e '/^CREATE DATABASE /d' -e '/^USE `/d'
}

# The dump as plain SQL on stdout, whether the file is gzipped or not.
read_dump() {
    local dump=$1
    if [[ "$dump" == *.gz ]]; then
        gzip -dc "$dump"
    else
        cat "$dump"
    fi
}

# Pipe the dump into the container, which cannot see the host's files. The single quotes are
# deliberate: the password must expand inside the container, not on the host.
restore_dump() {
    # shellcheck disable=SC2016
    read_dump "$1" | drop_database_statements | compose exec -T v1db sh -c \
        'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; exec mariadb -uroot rssphaser_v1_import'
}

# Stop and remove the container together with its anonymous volume. It is safe to call when
# there is nothing to remove, and runs on every exit path (and once at the start: a run killed
# by SIGKILL or a Docker crash leaves its container and volume, and the next run would meet a
# server with the old random password).
cleanup() {
    compose rm -s -f -v v1db
}

run_import() {
    local owner=$1 dry_run=$2
    # --no-deps: the stack is already up. -T: no terminal in CI. The bare "-e V1_DB_PASSWORD"
    # takes the value from this shell's environment, so it is not on the command line.
    compose run --rm --no-deps -T \
        -e V1_DB_HOST=v1db -e V1_DB_PORT=3306 -e V1_DB_NAME="$V1_DATABASE" \
        -e V1_DB_USER=root -e V1_DB_PASSWORD \
        web python manage.py import_v1 --owner "$owner" ${dry_run:+"$dry_run"}
}

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then usage; fi
DUMP=$1
OWNER=$2
DRY_RUN=${3:-}
if [ -n "$DRY_RUN" ] && [ "$DRY_RUN" != "--dry-run" ]; then usage; fi
if [ ! -r "$DUMP" ]; then echo "cannot read $DUMP" >&2; exit 2; fi

V1_IMPORT_PASSWORD=$(generate_password)
V1_DB_PASSWORD=$V1_IMPORT_PASSWORD
export V1_IMPORT_PASSWORD V1_DB_PASSWORD

# Set before "up" so a container that starts but never turns healthy is removed as well.
trap cleanup EXIT
cleanup
compose up -d --wait v1db
restore_dump "$DUMP"
run_import "$OWNER" "$DRY_RUN"
