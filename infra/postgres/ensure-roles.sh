#!/bin/sh
# Creates or updates OneChat's database roles and database so they always match infra/.env.
# Safe to run any number of times. Runs inside the postgres container on every start
# (see onechat-entrypoint.sh), over the local socket, as the superuser.
set -eu

: "${ONECHAT_DB_OWNER_PASSWORD:?missing in infra/.env}"
: "${ONECHAT_DB_APP_PASSWORD:?missing in infra/.env}"
: "${ONECHAT_DB_PLATFORM_PASSWORD:?missing in infra/.env}"
: "${ONECHAT_DB_GATEWAY_PASSWORD:?missing in infra/.env}"
DB="${ONECHAT_DB_NAME:-onechat}"
SU="${POSTGRES_USER:-postgres}"
PSQL="psql -v ON_ERROR_STOP=1 -X -q --username $SU ${PGHOST:+--host $PGHOST}"

# Roles: create when missing, then always set attributes and password (so a changed .env takes effect).
$PSQL --dbname postgres \
  -v owner_pw="$ONECHAT_DB_OWNER_PASSWORD" -v app_pw="$ONECHAT_DB_APP_PASSWORD" \
  -v platform_pw="$ONECHAT_DB_PLATFORM_PASSWORD" -v gateway_pw="$ONECHAT_DB_GATEWAY_PASSWORD" \
  -v su_pw="${POSTGRES_PASSWORD:-}" -v su="$SU" -v db="$DB" <<'SQL'
SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['onechat_owner','onechat_app','onechat_platform','onechat_gateway']) AS r
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) \gexec
SELECT format('ALTER ROLE onechat_owner LOGIN NOBYPASSRLS PASSWORD %L', :'owner_pw') \gexec
SELECT format('ALTER ROLE onechat_app LOGIN NOBYPASSRLS CONNECTION LIMIT 60 PASSWORD %L', :'app_pw') \gexec
SELECT format('ALTER ROLE onechat_platform LOGIN BYPASSRLS CONNECTION LIMIT 30 PASSWORD %L', :'platform_pw') \gexec
SELECT format('ALTER ROLE onechat_gateway LOGIN NOBYPASSRLS CONNECTION LIMIT 20 PASSWORD %L', :'gateway_pw') \gexec
SELECT format('ALTER ROLE %I PASSWORD %L', :'su', :'su_pw') WHERE :'su_pw' <> '' \gexec
SELECT format('CREATE DATABASE %I OWNER onechat_owner', :'db') WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
SELECT format('ALTER DATABASE %I OWNER TO onechat_owner', :'db') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO onechat_app, onechat_platform, onechat_gateway', :'db') \gexec
SQL

$PSQL --dbname "$DB" <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO onechat_owner;
SQL
echo "onechat: database roles are in place"
