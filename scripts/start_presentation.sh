#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PATH="/usr/local/bin:/opt/homebrew/bin:$HOME/.orbstack/bin:$PATH"
export ATLAS_HTTP_PORT=${ATLAS_HTTP_PORT:-18416}
case "$ATLAS_HTTP_PORT" in
  18416|18418) ;;
  *) echo 'Choose port 18416 or rehearsal port 18418.' >&2; exit 2 ;;
esac
export ATLAS_CLICKHOUSE_PORT=$((ATLAS_HTTP_PORT+1))
export ATLAS_CLICKHOUSE_CONTAINER=atlas-slides-$ATLAS_HTTP_PORT-clickhouse
export ATLAS_ENABLE_ORDER_BENCHMARK=0
project=atlas-slides-$ATLAS_HTTP_PORT
compose_slides() {
  docker compose -p "$project" -f compose.yaml -f compose.presentation.yaml --profile atlas "$@"
}
url=http://127.0.0.1:$ATLAS_HTTP_PORT
if [ "${1:-}" = stop ]; then
  compose_slides stop
  exit
fi
if curl -fsS --max-time 2 "$url/health" >/dev/null 2>&1 && [ -z "$(compose_slides ps -q atlas)" ]; then
  echo "An existing service is using $url. Use ATLAS_HTTP_PORT=18418 for an isolated rehearsal." >&2
  exit 1
fi
compose_slides up -d --build --wait --wait-timeout 180 atlas
curl -fsS --max-time 10 "$url/api/status" | grep -Eq '"transport" *: *"kafka"'
curl -fsS --max-time 10 "$url/plan-b.html" -o /dev/null
echo "$url/plan-b.html"
if [ "${1:-}" = open ]; then open "$url/plan-b.html"; fi
