#!/bin/bash
# run.sh [-m MINUTES] [-s SEED] [-j JOBS] [-r SEQUENCE] [-- TEST FLAGS]
# Searches for event orders that break the recording-to-card promises, or replays one order.
# Needs TEST_DATABASE_URL and FIRESTORE_EMULATOR_HOST: run it under scripts/with-postgres.sh
# and scripts/with-firestore.sh, which start them. Each job searches from its own seed.
set -euo pipefail
minutes=5 seed=1 jobs=1 replay=
while getopts m:s:j:r: flag; do
    case $flag in
    m) minutes=$OPTARG ;; s) seed=$OPTARG ;; j) jobs=$OPTARG ;; r) replay=$OPTARG ;;
    *) exit 2 ;;
    esac
done
shift $((OPTIND - 1))
: "${TEST_DATABASE_URL:?run under scripts/with-postgres.sh}" "${FIRESTORE_EMULATOR_HOST:?run under scripts/with-firestore.sh}"
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/seqsearch.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

# The driver joins package main of the worker, and the standard time package gets a
# virtual clock. Both exist in this one test binary; no file in the tree changes.
std=$(cd "$root" && go env GOROOT)/src/time
sed -e 's/^func Now() Time {/func realNow() Time {/' -e '/^\/\/go:linkname Now$/d' \
    -e 's/t\.wall&hasMonotonic != 0 && !runtimeIsBubbled()/false/' "$std/time.go" >"$work/time.go"
if ! grep -q '^func realNow' "$work/time.go" || [[ $(grep -c '^	if false {' "$work/time.go") != 2 ]]; then
    echo "run.sh: this Go version's time.go looks different; fix the sed lines above" >&2
    exit 2
fi
{
    printf '{"Replace":{"%s":"%s","%s":"%s"' "$std/time.go" "$work/time.go" "$std/seqsearch.go" "$here/driver/clock/clock.go"
    for file in "$here"/driver/*.go; do
        name=$(basename "$file" .go)
        printf ',"%s/cmd/workerd/zz_seqsearch_%s_test.go":"%s"' "$root" "${name%_test}" "$file"
    done
    printf '}}\n'
} >"$work/overlay.json"
(cd "$root" && go test -c -vet=off -tags seqsearch -overlay "$work/overlay.json" -o "$work/seqsearch" ./cmd/workerd)

cd "$work"
status=0
if [[ -n $replay ]]; then
    ./seqsearch -test.v -test.run '^TestSequences$' -test.timeout 0 -seq.replay "$replay" "$@" || status=$?
    exit "$status"
fi
pids=()
for ((i = 0; i < jobs; i++)); do
    ./seqsearch -test.run '^TestSequences$' -test.timeout 0 -seq.seed $((seed + i)) -seq.minutes "$minutes" "$@" &
    pids+=($!)
done
for pid in "${pids[@]}"; do wait "$pid" || status=1; done
exit "$status"
