#!/bin/bash
# Exercise real, overlapping servers and the no-tools preset paths.
set -euo pipefail
cd "$(dirname "$0")"
for pair in postgres:TEST_DATABASE_URL redis:REDIS_TEST_ADDR firestore:FIRESTORE_EMULATOR_HOST; do
    key=${pair#*:}
    env PATH=/nonexistent "$key=preset" /bin/bash "with-${pair%:*}.sh" /bin/bash -c '[[ ${!1} == preset ]]' _ "$key"
done

unset TEST_DATABASE_URL REDIS_TEST_ADDR
export TEST_REDIS_REQUIRED=1
work=$(mktemp -d "${TMPDIR:-/tmp}/test-ports.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
pids=()
for i in 1 2; do
    bash with-postgres.sh bash with-redis.sh bash -ec '
        pg=${TEST_DATABASE_URL##*:}
        printf "%s\n%s\n" "${pg%%/*}" "${REDIS_TEST_ADDR##*:}" >"$1/$2.tmp"
        mv "$1/$2.tmp" "$1/$2.ready"
        for _ in {1..600}; do
            if [[ -f $1/1.ready && -f $1/2.ready ]]; then exit 0; fi
            sleep 0.05
        done
        exit 1
    ' _ "$work" "$i" &
    pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do
    wait "$pid" || failed=1
done
[[ $failed == 0 ]]
cat "$work"/*.ready
[[ $(sort -u "$work"/*.ready | wc -l) -eq 4 ]]
