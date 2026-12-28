#!/usr/bin/env bash
# GitHub-hosted temporary Linux runner only. No external model and no uploaded evidence.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
umask 077
home=$(mktemp -d "$RUNNER_TEMP/snow.XXXXXXXX")
export SNOW_ROOT="$home/service" SNOW_WAL="$home/wal" SNOW_VAULT="$home/bundles" SNOW_RESTORE="$home/recovery"
export SNOW_LISTEN=127.0.0.1 SNOW_HOST=novel.test
export COMPOSE_PROJECT_NAME="snowci${GITHUB_RUN_ID}x${GITHUB_RUN_ATTEMPT}"
sudo sh ops/provision.sh "$SNOW_ROOT" "$SNOW_WAL" "$SNOW_VAULT" "$SNOW_RESTORE"
# Let Compose resolve parent paths. Secret files retain their dedicated ownership.
sudo chown "$(id -u):$(id -g)" "$SNOW_ROOT" "$SNOW_ROOT/secrets"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=novel.test \
    -addext subjectAltName=DNS:novel.test -keyout "$home/key" -out "$home/cert"
sudo install -m 0400 "$home/key" "$SNOW_ROOT/secrets/privkey.pem"
sudo install -m 0400 "$home/cert" "$SNOW_ROOT/secrets/fullchain.pem"
docker compose --profile maintenance config -q
docker compose -f compose.yaml -f ops/model.yaml config -q
docker compose --profile maintenance build
trap 'docker compose stop' EXIT
docker compose up -d --wait --wait-timeout 180
docker compose exec -T web nginx -t
docker compose exec -T api sh -ec 'test ! -e /run/secrets/model_key && test ! -e /run/secrets/snow_queue && test ! -e /run/secrets/snow_migrate'
request() {
    curl -sS --noproxy '*' --resolve novel.test:443:127.0.0.1 --cacert "$home/cert" --max-time 15 "$@"
}
request --retry 12 --retry-connrefused --retry-delay 1 -f https://novel.test/ | grep -q 'id="root"'
request -f https://novel.test/api/health | grep -q '"ok":true'
[[ $(request -o /dev/null -w '%{http_code}' -H 'Origin: https://other.test' https://novel.test/api/health) == 403 ]]
[[ $(request -o /dev/null -w '%{http_code}' https://novel.test/api/books) == 401 ]]
printf '{"username":"synthetic","password":"%s"}' "$(openssl rand -hex 32)" | \
    request -f -o /dev/null -c "$home/session" -H 'Content-Type: application/json' \
    -H 'Origin: https://novel.test' -H 'X-Snow-Novel: 1' --data-binary @- https://novel.test/api/auth/register
request -f -b "$home/session" https://novel.test/api/auth/me | grep -q '"username":"synthetic"'
for process in dispatch interactive batch; do
    docker compose exec -T "$process" sh -ec 'test ! -e /run/secrets/model_key'
done
docker compose stop web api dispatch interactive batch
docker compose run --rm --no-deps backup backup /vault/ci --release "$GITHUB_SHA"
checksum=$(sudo sha256sum "$SNOW_VAULT/ci/manifest.json" | cut -d' ' -f1)
docker compose run --rm --no-deps restore restore /vault/ci /recovery/ci --checksum "$checksum"
