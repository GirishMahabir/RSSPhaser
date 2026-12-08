#!/bin/bash
# Database backup for the compose "backup" profile.
#
#   backup.sh        take one backup now, then run forever with one backup a day at 02:15 UTC
#   backup.sh once   take one backup and exit (used by CI and for manual backups)
#
# Settings come from the environment: DB_HOST, DB_NAME, DB_USER and MYSQL_PWD (the password;
# the MariaDB tools read it from there, so it never appears in a process list).
# Backups go to /backups. Besides the dumps the script keeps two small status files there,
# last-success and last-failure, each holding "<ISO time> <reason>". They are never deleted,
# so whoever reads them compares the two times to learn how the latest run went.
#
# bash rather than plain sh: the dump is piped into gzip and "pipefail" is how a failing dump
# is noticed.
set -euo pipefail

# Dumps hold every user's data: readable by the owner only.
umask 077

BACKUP_DIR=${BACKUP_DIR:-/backups}
KEEP=14
RUN_AT="02:15"

now_iso() {
    date -u +%Y-%m-%dT%H:%M:%SZ
}

# Write the status file (success or failure) with the time and a one-line reason. It is
# written under a temporary name and renamed, so a reader never sees a half-written file.
write_status() {
    local name=$1 reason=$2
    local temporary="$BACKUP_DIR/.last-$name.tmp"
    echo "$(now_iso) $reason" > "$temporary"
    # The umask above would make this file private, but the web and scheduler containers run
    # as another user and must read it; it holds only a time and a reason.
    chmod 644 "$temporary"
    mv "$temporary" "$BACKUP_DIR/last-$name"
}

# A container killed in the middle of a dump leaves a .partial file behind; it is never a
# valid backup, so clear it at start.
remove_stale_partials() {
    rm -f "$BACKUP_DIR"/rssphaser-*.sql.gz.partial
}

# Dump the database into the given file. The dump goes to a temporary name first so that
# an interrupted or failed run never leaves a truncated file that looks like a backup.
dump() {
    local target=$1
    local partial="$target.partial"
    # --single-transaction gives a consistent snapshot without locking the tables.
    if ! mariadb-dump --single-transaction --routines \
            --host "$DB_HOST" --user "$DB_USER" "$DB_NAME" | gzip > "$partial"; then
        rm -f "$partial"
        return 1
    fi
    mv "$partial" "$target"
}

# Delete all but the newest $KEEP dumps. The shell expands the glob in alphabetical order and
# the UTC timestamp in the name makes that oldest first.
prune_old() {
    local dumps=("$BACKUP_DIR"/rssphaser-*.sql.gz)
    local surplus=$((${#dumps[@]} - KEEP))
    local i
    for ((i = 0; i < surplus; i++)); do
        rm -f "${dumps[i]}"
    done
}

backup_once() {
    local target
    target="$BACKUP_DIR/rssphaser-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
    # Run inside "if" so a failure is recorded in last-failure instead of ending the script
    # (and, in the daily loop, the container).
    if dump "$target"; then
        prune_old
        write_status success "wrote $(basename "$target")"
    else
        write_status failure "mariadb-dump failed"
        echo "backup failed" >&2
        return 1
    fi
}

seconds_until_next_run() {
    local now next
    now=$(date -u +%s)
    next=$(date -u -d "today $RUN_AT" +%s)
    if [ "$next" -le "$now" ]; then
        next=$(date -u -d "tomorrow $RUN_AT" +%s)
    fi
    echo $((next - now))
}

run_daily() {
    # One backup at start, so a status file exists within minutes: the health page and the
    # alerts can then tell a service that is waiting for 02:15 from one that never runs.
    backup_once || true
    while true; do
        sleep "$(seconds_until_next_run)"
        # A failed run is already recorded; the next day gets another try.
        backup_once || true
    done
}

remove_stale_partials

case "${1:-daily}" in
    once) backup_once ;;
    daily) run_daily ;;
    *) echo "usage: backup.sh [once]" >&2; exit 2 ;;
esac
