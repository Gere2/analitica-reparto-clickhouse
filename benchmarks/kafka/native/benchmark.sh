#!/bin/bash
# Each run owns a new Compose project. Only JSON and console logs survive.
set -euo pipefail
cd "$(dirname "$0")"
events=${1:-120000}
storage=${2:-ram}
variant=${3:-baseline}
project="atlas-native-$(date -u +%Y%m%d%H%M%S)-$$"
export ATLAS_BENCH_IMAGE=${ATLAS_BENCH_IMAGE:-atlas-native-lab:local}
lab_compose() {
  if [[ $storage == disk ]]; then
    docker compose -p "$project" -f compose.yaml -f disk.yaml "$@"
  else
    docker compose -p "$project" -f compose.yaml "$@"
  fi
}
[[ $storage == disk || $storage == ram ]] && [[ $variant == baseline || $variant == tuned || $variant == interactive || $variant == balanced ]] ||
  { echo 'Usage: benchmark.sh EVENTS [ram|disk] [baseline|tuned|interactive|balanced]' >&2; exit 2; }
report=$(mktemp)
clean_lab() {
  rm -f "$report"
  lab_compose --profile benchmark down --volumes --timeout 15 >&2
}
trap clean_lab EXIT
if ! docker image inspect "$ATLAS_BENCH_IMAGE" >/dev/null 2>&1; then
  lab_compose build load >&2
fi
lab_compose up -d --wait --wait-timeout 90 kafka clickhouse >&2
# The bounded RAM profile needs the broker's retention task to be running.
if [[ $storage == ram ]]; then sleep 34; fi
lab_compose run --rm -T load "$events" "--$variant" > "$report"
if [[ $storage == disk ]]; then
  echo 'Recreating Kafka and ClickHouse with the original named volumes' >&2
  lab_compose stop --timeout 30 clickhouse >&2
  lab_compose stop --timeout 30 kafka >&2
  lab_compose up -d --force-recreate --wait --wait-timeout 90 kafka clickhouse >&2
  lab_compose run --rm -T load --verify-restart < "$report"
else
  cat "$report"
fi
