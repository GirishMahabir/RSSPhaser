#!/bin/bash
# Use a v1 production database dump with v2.
#
#   import-v1.sh import  <dump.sql|dump.sql.gz> <owner> [--dry-run]
#   import-v1.sh compare <dump.sql|dump.sql.gz> <owner> [compare_v1 options]
#
# import: moves the v1 data into v2. <owner> is the v2 user who receives the data (normally
#   the bootstrapped administrator). --dry-run runs the whole import, prints the report and
#   saves nothing.
# compare: reports which items v1 and v2 matched in a time window ("manage.py compare_v1"),
#   for example: compare <dump> admin --since 2026-01-05 --until 2026-01-06. Everything after
#   <owner> is passed to compare_v1 unchanged. It saves nothing.
#
# Both restore the dump into a throwaway MariaDB container (compose service "v1db", database
# rssphaser_v1_import) with a random root password; the Django command reads it from there,
# and the container with its volume is removed on every exit path. The production "db"
# container is never touched and v2 never connects to the live v1 database.
#
# Which stack to use comes from V2_COMPOSE_FILE and V2_ENV_FILE (defaults: compose.v2.yml and
# .env.v2), so CI and operators call the script the same way. Set them inline for one command,
# never export them: Docker Compose reads its own COMPOSE_FILE, and a variable left exported
# would point a later v1 command in the same shell at the v2 stack. Hence the V2_ prefix.
#
# bash rather than plain sh: "pipefail" makes a failing gzip stop the restore.
set -euo pipefail

V2_COMPOSE_FILE=${V2_COMPOSE_FILE:-compose.v2.yml}
V2_ENV_FILE=${V2_ENV_FILE:-.env.v2}
V1_DATABASE=rssphaser_v1_import

usage() {
    echo "usage: import-v1.sh import  <dump.sql|dump.sql.gz> <owner> [--dry-run]" >&2
    echo "       import-v1.sh compare <dump.sql|dump.sql.gz> <owner> [compare_v1 options]" >&2
    exit 2
}

compose() {
    docker compose --env-file "$V2_ENV_FILE" -f "$V2_COMPOSE_FILE" --profile v1import "$@"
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

# Run "manage.py <arguments>" in a one-off web container that reads the restored database.
# --no-deps: the stack is already up. -T: no terminal in CI. The bare "-e V1_DB_PASSWORD"
# takes the value from this shell's environment, so it is not on the command line.
run_manage() {
    compose run --rm --no-deps -T \
        -e V1_DB_HOST=v1db -e V1_DB_PORT=3306 -e V1_DB_NAME="$V1_DATABASE" \
        -e V1_DB_USER=root -e V1_DB_PASSWORD \
        web python manage.py "$@"
}

# restore -> run -> cleanup, the same for both subcommands; they differ only in the command.
restore_and_run() {
    local dump=$1
    shift
    V1_IMPORT_PASSWORD=$(generate_password)
    V1_DB_PASSWORD=$V1_IMPORT_PASSWORD
    export V1_IMPORT_PASSWORD V1_DB_PASSWORD

    # Set before "up" so a container that starts but never turns healthy is removed as well.
    trap cleanup EXIT
    cleanup
    compose up -d --wait v1db
    restore_dump "$dump"
    run_manage "$@"
}

# "import" takes nothing after the owner but an optional --dry-run.
check_import_options() {
    if [ "$#" -gt 1 ]; then usage; fi
    if [ "$#" -eq 1 ] && [ "$1" != "--dry-run" ]; then usage; fi
}

main() {
    if [ "$#" -lt 3 ]; then usage; fi
    local subcommand=$1 dump=$2 owner=$3 manage_command
    shift 3
    case "$subcommand" in
        import) check_import_options "$@"; manage_command=import_v1 ;;
        compare) manage_command=compare_v1 ;;
        *) usage ;;
    esac
    if [ ! -r "$dump" ]; then echo "cannot read $dump" >&2; exit 2; fi
    restore_and_run "$dump" "$manage_command" --owner "$owner" "$@"
}

main "$@"
