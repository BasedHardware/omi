#!/usr/bin/env bash
# The one command. No option: about five minutes, for a pull request. --night: four hours of new seeds.
set -euo pipefail
cd "$(dirname "$0")/../../.."
stack=(bash backend/testing/listen_pusher_stack/run.sh --lifecycle-only)
if [[ "${1:-}" == --night ]]; then
  shift
  # The stack's emulator ends the run after this long, so leave room for the start and the last journeys.
  export OMI_STACK_EMULATOR_MAX_TOTAL_SECONDS="${OMI_STACK_EMULATOR_MAX_TOTAL_SECONDS:-16200}"
  stack+=(--everything --minutes 240 --first-seed "$(date -u +%y%m%d)0000")
fi
if [[ " $* " != *" --scenarios-only "* ]]; then
  stack=(bash backend-go/scripts/with-postgres.sh "${stack[@]}")
fi
exec "${stack[@]}" "$@"
