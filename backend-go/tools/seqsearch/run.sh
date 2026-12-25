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
# One publisher at a time, or a seed could not say which of four makes the n-th commit.
publishers=$root/cmd/workerd/session_publish.go
sed -E 's/(publicationWorkers *= )[0-9]+/\11/' "$publishers" >"$work/publishers.go"
{
    printf '{"Replace":{"%s":"%s","%s":"%s","%s":"%s"' "$std/time.go" "$work/time.go" \
        "$std/seqsearch.go" "$here/testdata/driver/clock/clock.go" "$publishers" "$work/publishers.go"
    for file in "$here"/testdata/driver/*.go; do
        name=$(basename "$file" .go)
        printf ',"%s/cmd/workerd/zz_seqsearch_%s_test.go":"%s"' "$root" "${name%_test}" "$file"
    done
    printf '}}\n'
} >"$work/overlay.json"
(cd "$root" && go test -c -vet=off -tags seqsearch -overlay "$work/overlay.json" -o "$work/seqsearch" ./cmd/workerd)

cd "$work"
export SEQSEARCH_ROOT=$root
if [[ -n $replay ]]; then
    ./seqsearch -test.v -test.run '^TestSequences$' -test.timeout 0 -seq.replay "$replay" "$@"
    exit
fi
seq "$seed" $((seed + jobs - 1)) |
    xargs -P "$jobs" -I{} ./seqsearch -test.run '^TestSequences$' -test.timeout 0 -seq.minutes "$minutes" "$@" -seq.seed {}
