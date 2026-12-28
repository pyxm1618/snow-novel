#!/bin/sh
# First install only. No clobber or ownership change on existing deployments.
set -euC
umask 077
if [ "$#" -ne 4 ] || [ "$(id -u)" -ne 0 ]; then
    echo "Run as root on Linux with four NEW paths: root wal vault recovery" >&2
    exit 2
fi
for path in "$@"; do
    case "$path" in /*) ;; *) echo "Absolute paths required" >&2; exit 2 ;; esac
    if [ -e "$path" ] || [ -L "$path" ]; then
        echo "Path already exists, refusing to provision $path" >&2
        exit 1
    fi
done
mkdir "$1" "$2" "$3" "$4"
mkdir "$1/pgdata" "$1/objects" "$1/secrets"
chown 999:999 "$1/pgdata" "$1/objects" "$2" "$3" "$4"
for name in snow_admin snow_migrate snow_app snow_queue; do
    openssl rand -hex 32 > "$1/secrets/$name"
    chmod 0400 "$1/secrets/$name"
    chown 999:999 "$1/secrets/$name"
done
