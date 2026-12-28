#!/bin/sh
# Do not pass database URLs in Compose variables, Docker metadata or argv.
set -eu
umask 077
url() {
    password=$(cat "/run/secrets/$1") || exit 1
    case "$password" in ''|*[!a-f0-9]*) exit 1 ;; esac
    [ "${#password}" = 64 ] || exit 1
    printf 'postgresql://%s:%s@/snow?host=/var/run/postgresql&port=5432' "$1" "$password"
}
case "$1" in
    migrate)
        MIGRATION_URL=$(url snow_migrate)
        export MIGRATION_URL
        python -m alembic upgrade head
        exec python -m alembic check ;;
    api)
        DATABASE_URL=$(url snow_app)
        export DATABASE_URL
        exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log --no-proxy-headers ;;
    interactive|batch|dispatch)
        QUEUE_URL=$(url snow_queue)
        export QUEUE_URL
        if [ "$1" != dispatch ]; then
            DATABASE_URL=$(url snow_app)
            export DATABASE_URL
        fi
        exec python -m app.queue "$1" ;;
    *) echo "Unknown service" >&2; exit 2 ;;
esac
