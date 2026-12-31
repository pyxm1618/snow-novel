#!/bin/sh
# Called once by the official PostgreSQL entrypoint, on a new cluster only.
set -eu
secret_dir=${SNOW_SECRETS:-/run/secrets}
app_password=$(cat "$secret_dir/snow_app")
queue_password=$(cat "$secret_dir/snow_queue")
migration_password=$(cat "$secret_dir/snow_migrate")
export app_password queue_password migration_password
psql -X -w -U postgres -d snow -q -v ON_ERROR_STOP=1 <<'SQL'
\getenv app app_password
\getenv queue queue_password
\getenv migration migration_password
BEGIN;
SET LOCAL password_encryption = 'scram-sha-256';
CREATE ROLE snow_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD :'app';
CREATE ROLE snow_queue LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD :'queue';
CREATE ROLE snow_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS PASSWORD :'migration';
ALTER DATABASE snow OWNER TO snow_migrate;
REVOKE ALL ON DATABASE snow FROM PUBLIC;
GRANT CONNECT ON DATABASE snow TO snow_app, snow_queue;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
COMMIT;
SQL
