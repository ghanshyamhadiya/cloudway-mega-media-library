#!/bin/sh
set -eu
umask 077

directory=/backups
interval=${BACKUP_INTERVAL_SECONDS:-86400}
keep=${BACKUP_KEEP:-14}

case "$interval" in ''|*[!0-9]*) exit 2 ;; esac
case "$keep" in ''|*[!0-9]*) exit 2 ;; esac
[ "$interval" -ge 300 ] && [ "$keep" -ge 2 ] || {
    echo "Backup interval must be at least 300 seconds and retention at least two archives." >&2
    exit 2
}

latest_dump() {
    find "$directory" -maxdepth 1 -type f -name 'cloudway-*.dump' | sort -r | head -n 1
}

fresh() {
    latest=$(latest_dump)
    [ -n "$latest" ] &&
        [ "$(( $(date +%s) - $(stat -c %Y "$latest") ))" -le "$1" ]
}

backup() (
    temporary=$(mktemp "$directory/.cloudway-XXXXXX")
    trap 'rm -f -- "$temporary"' EXIT
    trap 'exit 1' HUP INT TERM
    suffix=${temporary##*-}
    archive="$directory/cloudway-$(date -u +%Y%m%dT%H%M%SZ)-$suffix.dump"

    pg_dump --format=custom --no-owner --no-privileges --file="$temporary" || exit 1
    pg_restore --list "$temporary" >/dev/null || exit 1
    mv -- "$temporary" "$archive" || exit 1
    printf 'Backup saved: %s\n' "$archive"

    # Retention runs only after publishing a complete new archive.
    find "$directory" -maxdepth 1 -type f -name 'cloudway-*.dump' |
        sort -r | tail -n "+$((keep + 1))" |
        while IFS= read -r old; do rm -f -- "$old"; done
)

case "${1:-schedule}" in
    once) backup ;;
    health) fresh "$((interval + 3600))" ;;
    schedule)
        trap 'exit 0' HUP INT TERM
        while :; do
            if ! fresh "$((interval - 1))"; then
                backup || echo "Backup failed. Retrying in five minutes." >&2
            fi
            sleep 300 &
            wait "$!"
        done
        ;;
    *) echo "Expected schedule, once, or health" >&2; exit 2 ;;
esac
