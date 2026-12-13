#!/usr/bin/env bash
# Creates infra/.env from infra/.env.example and fills every empty secret. Safe to run again: values that are
# already set are never changed (changing ONECHAT_KEKS would make stored provider keys unreadable).
#   scripts/init-env.sh --domain chat.example.com      (on the server)
#   scripts/init-env.sh --domain localhost              (local testing)
set -euo pipefail
cd "$(dirname "$0")/.."
ENV=infra/.env
domain=""
while [ $# -gt 0 ]; do
  case "$1" in
    --domain) domain="${2:-}"; shift 2 ;;
    *) echo "usage: scripts/init-env.sh [--domain your.domain]" >&2; exit 2 ;;
  esac
done

[ -f "$ENV" ] || { cp infra/.env.example "$ENV"; echo "created $ENV"; }
chmod 600 "$ENV"
sed -i 's/\r$//' "$ENV"

set_value() {            # set_value KEY VALUE [only-if-empty]
  local key="$1" value="$2" only_empty="${3:-}" tmp
  tmp="$(mktemp)"
  awk -v k="$key" -v v="$value" -v oe="$only_empty" '
    BEGIN { done = 0 }
    index($0, k "=") == 1 { cur = substr($0, length(k) + 2); if (oe == "" || cur == "") print k "=" v; else print; done = 1; next }
    { print }
    END { if (!done) print k "=" v }' "$ENV" > "$tmp"
  cat "$tmp" > "$ENV"; rm -f "$tmp"
}

echo "generating secrets (the first run builds the api image, which takes a few minutes)…"
secrets="$(docker compose -f infra/docker-compose.yml --env-file "$ENV" run --rm --no-deps -T api onechat generate-secrets)"
while IFS= read -r line; do
  [[ "$line" =~ ^[A-Z_]+= ]] || continue
  set_value "${line%%=*}" "${line#*=}" only-empty
done <<< "$secrets"

if [ -n "$domain" ]; then
  scheme=https
  set_value ONECHAT_DOMAIN "$domain"
  set_value ONECHAT_PUBLIC_BASE_URL "$scheme://$domain"
  set_value ONECHAT_CONSOLE_ORIGINS "$scheme://$domain"
fi
echo "done: $ENV is ready. Keep a copy of it somewhere safe (a password manager)."
