#!/usr/bin/env bash
# OneChat backup: Postgres, uploaded files and brand images, OpenSearch snapshot, Redis, a manifest — one archive.
#
#   scripts/backup.sh                    # run from the repo root on the server (cron: see docs/runbook.md#backups)
#
# Settings come from infra/.env (or the environment):
#   ONECHAT_BACKUP_DIR            where archives go                     (default /var/backups/onechat)
#   ONECHAT_BACKUP_KEEP_DAYS      delete local archives older than this (default 14)
#   ONECHAT_BACKUP_AGE_RECIPIENT  age public key; when set the archive is encrypted AND includes infra/.env
#                                 (the key-encryption keys without which stored provider keys cannot be read)
#   ONECHAT_BACKUP_REMOTE         rclone destination for an off-server copy, e.g. b2:onechat-backups (optional)
#   ONECHAT_BACKUP_METRICS_DIR    node-exporter textfile directory for the BackupMissing alert (optional)
# Exit status is non-zero on any failure; a failed run never replaces or deletes a good archive.
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ONECHAT_ENV_FILE:-$ROOT/infra/.env}"
if [[ -f "$ENV_FILE" ]]; then
  # only the backup settings; the rest of .env is not exported into this shell
  while IFS='=' read -r k v; do
    v="${v%$'\r'}"   # tolerate Windows line endings
    [[ "$k" =~ ^ONECHAT_BACKUP_[A-Z_]+$ ]] && [[ -z "${!k:-}" ]] && export "$k=$v"
  done < <(grep -E '^ONECHAT_BACKUP_[A-Z_]+=' "$ENV_FILE" || true)
fi
DIR="${ONECHAT_BACKUP_DIR:-/var/backups/onechat}"
KEEP="${ONECHAT_BACKUP_KEEP_DAYS:-14}"
RECIPIENT="${ONECHAT_BACKUP_AGE_RECIPIENT:-}"
REMOTE="${ONECHAT_BACKUP_REMOTE:-}"
METRICS_DIR="${ONECHAT_BACKUP_METRICS_DIR:-}"
COMPOSE=(${ONECHAT_COMPOSE:-docker compose -f "$ROOT/infra/docker-compose.yml" --env-file "$ENV_FILE"})

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
work="$DIR/.$stamp.partial"
log() { printf '%s backup: %s\n' "$(date -u +%H:%M:%S)" "$*" >&2; }
fail() { log "FAILED: $*"; exit 1; }
cleanup() { rm -rf "$work"; }
trap cleanup EXIT
trap 'fail "line $LINENO: $BASH_COMMAND"' ERR

mkdir -p "$DIR" "$work"
x() { "${COMPOSE[@]}" exec -T "$@"; }

log "postgres"
x postgres pg_dump -U postgres -d onechat --format=custom --compress=6 --no-password > "$work/postgres.dump"
x postgres pg_dumpall -U postgres --globals-only --no-role-passwords > "$work/postgres-globals.sql"
x postgres pg_restore --list < "$work/postgres.dump" > /dev/null || fail "pg_restore cannot read the dump"
revision="$(x postgres psql -U postgres -d onechat -tAc 'SELECT version_num FROM alembic_version' | tr -d '[:space:]')"

log "files and brand images"
x api tar -C /data -czf - files public > "$work/files.tar.gz"
tar -tzf "$work/files.tar.gz" > /dev/null || fail "file archive is unreadable"

log "opensearch snapshot"
os() { x opensearch curl -fsS -H 'Content-Type: application/json' "$@"; }
os -XPUT "localhost:9200/_snapshot/onechat" -d '{"type":"fs","settings":{"location":"/usr/share/opensearch/snapshots","compress":true}}' > /dev/null
snap="$(echo "$stamp" | tr '[:upper:]' '[:lower:]')"
result="$(os -XPUT "localhost:9200/_snapshot/onechat/$snap?wait_for_completion=true" \
  -d '{"indices":"onechat_*","include_global_state":false}')"
grep -q '"state":"SUCCESS"' <<<"$result" || fail "snapshot did not succeed: $result"
# keep the last 7 snapshots in the repository (older ones are inside older archives)
for old in $(os "localhost:9200/_cat/snapshots/onechat?h=id&s=start_epoch" | head -n -7); do
  os -XDELETE "localhost:9200/_snapshot/onechat/$old" > /dev/null
done
x opensearch tar -C /usr/share/opensearch -czf - snapshots > "$work/opensearch.tar.gz"

log "redis (rate limits, monthly counters, sessions)"
x redis redis-cli SAVE > /dev/null
x redis cat /data/dump.rdb > "$work/redis.rdb"

with_secrets=false
if [[ -n "$RECIPIENT" ]]; then
  cp "$ENV_FILE" "$work/env"
  with_secrets=true
fi
(
  cd "$work"
  sums="$(sha256sum -- * | awk '{printf "%s\"%s\":\"%s\"", (NR>1?",":""), $2, $1}')"
  printf '{"created_at":"%s","alembic_revision":"%s","snapshot":"%s","includes_secrets":%s,"sha256":{%s}}\n' \
    "$stamp" "$revision" "$snap" "$with_secrets" "$sums" > manifest.json
)

name="onechat-$stamp.tar"
if [[ -n "$RECIPIENT" ]]; then
  tar -C "$work" -cf - . | age -r "$RECIPIENT" > "$DIR/.$name.age.tmp"
  mv "$DIR/.$name.age.tmp" "$DIR/$name.age"
  out="$DIR/$name.age"
else
  log "note: not encrypted, so infra/.env is NOT included — keep a copy of it in your password manager"
  tar -C "$work" -cf "$DIR/.$name.tmp" .
  mv "$DIR/.$name.tmp" "$DIR/$name"
  out="$DIR/$name"
fi
size="$(stat -c %s "$out")"
log "wrote $out ($size bytes)"

if [[ -n "$REMOTE" ]]; then
  log "copying to $REMOTE"
  rclone copy --no-traverse "$out" "$REMOTE" || fail "off-server copy failed (the local archive is kept)"
fi

find "$DIR" -maxdepth 1 -name 'onechat-*.tar*' -mtime "+$KEEP" -print -delete | sed 's/^/removed old: /' >&2 || true

if [[ -n "$METRICS_DIR" ]]; then
  mkdir -p "$METRICS_DIR"
  printf '# HELP onechat_backup_last_success_timestamp_seconds Unix time of the last successful backup\n# TYPE onechat_backup_last_success_timestamp_seconds gauge\nonechat_backup_last_success_timestamp_seconds %s\n# HELP onechat_backup_last_size_bytes Size of the last backup archive\n# TYPE onechat_backup_last_size_bytes gauge\nonechat_backup_last_size_bytes %s\n' \
    "$(date +%s)" "$size" > "$METRICS_DIR/.onechat_backup.prom.tmp"
  mv "$METRICS_DIR/.onechat_backup.prom.tmp" "$METRICS_DIR/onechat_backup.prom"
fi
echo "$out"
