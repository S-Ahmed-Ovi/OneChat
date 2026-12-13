#!/usr/bin/env bash
# Restore a OneChat backup made by scripts/backup.sh onto this server (same or new).
#
#   scripts/restore.sh /var/backups/onechat/onechat-20261210T020000Z.tar[.age] [--yes] [--identity key.txt]
#
# What it does, in order:
#   1. unpacks (and decrypts with age) into a temporary directory and checks every sha256 in the manifest;
#   2. stops api, worker and caddy so nothing writes during the restore;
#   3. replaces the database (pg_restore --clean, in one transaction) and checks the Alembic revision;
#   4. replaces uploaded files and brand images;
#   5. deletes the onechat_* indexes and restores them, with their aliases, from the snapshot;
#   6. restores Redis (monthly message counters, rate limits) — optional, skipped with --skip-redis;
#   7. starts everything and waits for /readyz.
# On a NEW server: copy infra/.env first (it holds the key-encryption keys; an encrypted backup contains it as
# "env"), run `make up` once so the volumes and roles exist, then run this script.
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ONECHAT_ENV_FILE:-$ROOT/infra/.env}"
COMPOSE=(${ONECHAT_COMPOSE:-docker compose -f "$ROOT/infra/docker-compose.yml" --env-file "$ENV_FILE"})
archive="" yes=false identity="" skip_redis=false
while (($#)); do
  case "$1" in
    --yes) yes=true ;;
    --identity) identity="$2"; shift ;;
    --skip-redis) skip_redis=true ;;
    -*) echo "unknown option $1" >&2; exit 2 ;;
    *) archive="$1" ;;
  esac
  shift
done
[[ -f "$archive" ]] || { echo "usage: scripts/restore.sh ARCHIVE [--yes] [--identity AGE_KEY_FILE] [--skip-redis]" >&2; exit 2; }
log() { printf '%s restore: %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }
fail() { log "FAILED: $*"; exit 1; }
trap 'fail "line $LINENO: $BASH_COMMAND"' ERR

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
if [[ "$archive" == *.age ]]; then
  [[ -n "$identity" ]] || fail "this archive is encrypted: pass --identity with the age private key file"
  age -d -i "$identity" "$archive" | tar -C "$work" -xf -
else
  tar -C "$work" -xf "$archive"
fi
[[ -f "$work/manifest.json" ]] || fail "no manifest.json: not a OneChat backup"
python3 - "$work" <<'PY'
import hashlib, json, pathlib, sys
d = pathlib.Path(sys.argv[1]); m = json.loads((d / "manifest.json").read_text())
for name, want in m["sha256"].items():
    got = hashlib.sha256((d / name).read_bytes()).hexdigest()
    if got != want:
        sys.exit(f"checksum mismatch for {name}")
print(f"backup from {m['created_at']}, schema revision {m['alembic_revision']}, secrets included: {m['includes_secrets']}")
PY
revision="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["alembic_revision"])' "$work/manifest.json")"
snap="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["snapshot"])' "$work/manifest.json")"

if ! $yes; then
  read -r -p "This REPLACES all OneChat data on this server with the backup. Type 'restore' to continue: " answer
  [[ "$answer" == "restore" ]] || fail "cancelled"
fi
x() { "${COMPOSE[@]}" exec -T "$@"; }

log "stopping api, worker and caddy"
"${COMPOSE[@]}" stop caddy api worker
"${COMPOSE[@]}" up -d postgres redis opensearch

log "postgres"
x postgres pg_restore -U postgres -d onechat --clean --if-exists --single-transaction --exit-on-error < "$work/postgres.dump"
got="$(x postgres psql -U postgres -d onechat -tAc 'SELECT version_num FROM alembic_version' | tr -d '[:space:]')"
[[ "$got" == "$revision" ]] || fail "schema revision after restore is $got, expected $revision"

log "files and brand images"
"${COMPOSE[@]}" run --rm --no-deps -T --entrypoint sh api -c 'rm -rf /data/files/* /data/public/* && tar -C /data -xzf -' < "$work/files.tar.gz"

log "opensearch"
x opensearch sh -c 'rm -rf /usr/share/opensearch/snapshots/* && tar -C /usr/share/opensearch -xzf -' < "$work/opensearch.tar.gz"
os() { x opensearch curl -fsS -H 'Content-Type: application/json' "$@"; }
os -XPUT "localhost:9200/_snapshot/onechat" -d '{"type":"fs","settings":{"location":"/usr/share/opensearch/snapshots","compress":true}}' > /dev/null
os -XDELETE "localhost:9200/onechat_*?expand_wildcards=all" > /dev/null || true
result="$(os -XPOST "localhost:9200/_snapshot/onechat/$snap/_restore?wait_for_completion=true" \
  -d '{"indices":"onechat_*","include_aliases":true,"include_global_state":false}')"
grep -q '"failed":0' <<<"$result" || fail "snapshot restore reported failures: $result"

if ! $skip_redis; then
  log "redis"
  "${COMPOSE[@]}" stop redis
  "${COMPOSE[@]}" run --rm --no-deps -T --entrypoint sh redis -c 'rm -f /data/appendonly.aof /data/appendonlydir/* 2>/dev/null; cat > /data/dump.rdb' < "$work/redis.rdb"
  # with AOF on, Redis would ignore dump.rdb at start; load from RDB once, then switch AOF back on
  "${COMPOSE[@]}" run --rm --no-deps -d --name onechat-redis-restore --entrypoint redis-server redis --appendonly no --dir /data > /dev/null
  sleep 2
  docker exec onechat-redis-restore redis-cli CONFIG SET appendonly yes > /dev/null
  sleep 2
  docker exec onechat-redis-restore redis-cli SHUTDOWN SAVE > /dev/null || true
  docker rm -f onechat-redis-restore > /dev/null 2>&1 || true
fi

log "starting everything"
"${COMPOSE[@]}" up -d
for _ in $(seq 1 60); do
  if x api python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=3)" 2>/dev/null; then
    log "done: /readyz is green. Sign in and spot-check a workspace's documents and an answer."
    exit 0
  fi
  sleep 5
done
fail "services started but /readyz is not green after 5 minutes; see docs/runbook.md#a-component-is-down"
