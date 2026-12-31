#!/usr/bin/env bash
# Only throwaway clusters. Keep test workers out of the browser and vault suites.
set -euo pipefail
umask 077
case "${1:-}" in backend|browser|recovery) ;; *) echo "Choose backend, browser or recovery" >&2; exit 2 ;; esac
root=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$root/backend"
unset PGHOST PGHOSTADDR PGPORT PGDATABASE PGSERVICE PGPASSWORD PGDATA PGUSER PGOPTIONS
unset SNOW_MODEL_KEY_FILE SNOW_MODEL_POLICY_FILE
PGHOST=$(mktemp -d /tmp/snow-ci.XXXXXXXX)
export PGHOST PGUSER=postgres PGPORT=5432 PGDATABASE=snow
stage=$(mktemp -d "${SNOW_TEST_PARENT:-/tmp}/snow-$1.XXXXXXXX")
stage=$(cd "$stage" && pwd -P)
export PRIVATE_STORAGE="$stage/objects" SNOW_SECRETS="$stage/secrets" SNOW_TEST_DATABASE=1
mkdir "$PRIVATE_STORAGE" "$SNOW_SECRETS" "$stage/wal"
for role in snow_admin snow_app snow_migrate snow_queue; do openssl rand -hex 32 > "$SNOW_SECRETS/$role"; done
initdb -D "$stage/data" -U postgres --auth-host=reject --auth-local=scram-sha-256 --pwfile="$SNOW_SECRETS/snow_admin" --locale=C --encoding=UTF8 > /dev/null
cat >> "$stage/data/postgresql.conf" <<CONFIG
listen_addresses = ''
unix_socket_directories = '$PGHOST'
log_min_error_statement = 'panic'
log_parameter_max_length_on_error = 0
archive_mode = on
archive_command = 'sh "$root/ops/archive.sh" "%p" "$stage/wal"'
CONFIG
children=()
stop() {
    for child in "${children[@]:-}"; do
        if [[ -n "$child" ]] && kill -0 "$child" 2>/dev/null; then kill "$child"; fi
    done
    local unexpected=0
    for child in "${children[@]:-}"; do
        if [[ -n "$child" ]]; then wait "$child" || [[ $? -eq 143 ]] || unexpected=1; fi
    done
    pg_ctl -D "$stage/data" -w -m fast stop
    rmdir "$PGHOST"
    [[ "$unexpected" -eq 0 ]]
}
pg_ctl -D "$stage/data" -w -l "$stage/postgres.log" start
trap stop EXIT
PGPASSWORD=$(cat "$SNOW_SECRETS/snow_admin") createdb snow
PGPASSWORD=$(cat "$SNOW_SECRETS/snow_admin") "$root/ops/init.sh"
export MIGRATION_URL="postgresql://snow_migrate:$(cat "$SNOW_SECRETS/snow_migrate")@/snow?host=$PGHOST&port=$PGPORT"
export DATABASE_URL="postgresql://snow_app:$(cat "$SNOW_SECRETS/snow_app")@/snow?host=$PGHOST&port=$PGPORT"
export QUEUE_URL="postgresql://snow_queue:$(cat "$SNOW_SECRETS/snow_queue")@/snow?host=$PGHOST&port=$PGPORT"
python -m alembic upgrade head
python -m alembic check
unset MIGRATION_URL
case "$1" in
    backend)
        python -m pytest -q ;;
    browser)
        api_port=$(python -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
        export SNOW_API_ORIGIN="http://127.0.0.1:$api_port" WEB_TEST_OUTPUT="$stage/screens"
        env -u QUEUE_URL COOKIE_SECURE=false python -m uvicorn app.main:app --host 127.0.0.1 --port "$api_port" --no-access-log &
        children+=("$!")
        env -u DATABASE_URL python -m app.queue dispatch &
        children+=("$!")
        for lane in interactive batch; do
            python -m app.queue "$lane" &
            children+=("$!")
        done
        curl --noproxy '*' -fs --retry 15 --retry-connrefused --retry-delay 1 "$SNOW_API_ORIGIN/api/health" || { echo "Test API not ready" >&2; exit 1; }
        unset QUEUE_URL DATABASE_URL SNOW_SECRETS
        cd "$root/web"
        npm run test:e2e
        for child in "${children[@]}"; do kill -0 "$child"; done ;;
    recovery)
        PGPASSWORD=$(cat "$SNOW_SECRETS/snow_admin") psql -Xw -qAt -v ON_ERROR_STOP=1 -f "$root/ops/health.sql"
        PYTHONPATH="$root/backend" python "$root/ops/drill.py" "$stage" ;;
esac
