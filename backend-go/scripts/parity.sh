#!/bin/bash
# parity.sh SUBCOMMAND [ARGS...]: run tools/parity and exit with ITS status.
#
# `make` turns every failing recipe into exit 2 and `go run` turns every failure into exit
# 1, so neither can carry the harness's three statuses (0 holds, 1 differences, 2 the run
# cannot be trusted). This script builds the tool, runs it, prints only what the tool
# printed (so the PARITY line is the last line of stdout, not the emulator's shutdown
# chatter) and exits with the tool's own status. The Makefile's parity targets call it.
#
# `run`, `faults` and `mutate` need the Firestore emulator and Redis and get them through
# the with-*.sh wrappers; every other subcommand runs with no service at all.
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ $# -eq 0 ]]; then
    echo "usage: parity.sh <run|selftest|drift|lanecheck|faults|mutate|doctor|digest> [flags]" >&2
    exit 2
fi
mkdir -p .parity/bin
go build -o .parity/bin/parity ./tools/parity

tool=(.parity/bin/parity)
services=()
case $1 in
    run | faults) services=(./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh) ;;
    mutate)
        go build -o .parity/bin/mutate ./tools/mutate
        shift
        tool=(.parity/bin/mutate -parity .parity/bin/parity)
        services=(./scripts/with-cloud.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh)
        set -- "$@"
        ;;
esac
if ((${#services[@]} == 0)); then
    exec "${tool[@]}" "$@"
fi

scratch=$(mktemp -d "${TMPDIR:-/tmp}/parity.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
# The tool writes its report to a file and its status beside it: the wrappers' own output
# and status (the emulator's, mostly) are noise unless the tool never ran.
wrapped=0
"${services[@]}" "${tool[@]}" -report "$scratch/report" "$@" >"$scratch/log" 2>&1 || wrapped=$?
if [[ ! -f $scratch/report.status ]]; then
    cat "$scratch/log" >&2
    echo "parity.sh: the tool did not run to completion (wrapper status $wrapped)" >&2
    exit 2
fi
status=$(cat "$scratch/report.status")
if [[ $status -eq 2 || ${PARITY_VERBOSE:-} == 1 ]]; then
    grep -v -E '^(i |⚠|✔)' "$scratch/log" >&2 || true
fi
cat "$scratch/report"
exit "$status"
