#!/bin/sh
# Starts Postgres with the official entrypoint, then makes sure OneChat's roles match infra/.env.
# The marker file /tmp/onechat-roles-ready tells the health check that setup has finished.
set -eu
rm -f /tmp/onechat-roles-ready

docker-entrypoint.sh "$@" &
pg_pid=$!
trap 'kill -TERM "$pg_pid" 2>/dev/null' TERM INT

# Wait for the real server. During first-time initialisation a temporary server listens on the
# socket only, so waiting for TCP on 127.0.0.1 skips that phase.
until pg_isready -q -h 127.0.0.1 -U "${POSTGRES_USER:-postgres}"; do
  kill -0 "$pg_pid" 2>/dev/null || { wait "$pg_pid"; exit $?; }
  sleep 1
done

tries=0
until PGHOST=/var/run/postgresql ensure-roles.sh; do
  tries=$((tries + 1))
  [ "$tries" -ge 10 ] && { echo "onechat: could not set up database roles" >&2; kill -TERM "$pg_pid"; wait "$pg_pid" || true; exit 1; }
  sleep 2
done
touch /tmp/onechat-roles-ready

wait "$pg_pid"
