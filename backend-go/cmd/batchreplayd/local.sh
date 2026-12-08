#!/usr/bin/env bash
# Build once, start private Postgres, and run the requested offline comparison.
set -euo pipefail
go_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
repo="$(dirname "$go_root")"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/batch-go-replay.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
unset TEST_DATABASE_URL
export REPLAY_TEMP="$scratch"
export REPLAY_ROOT="$repo"
export BATCH_METER_LOOPBACK=1
(
    cd "$go_root"
    go build -o "$scratch/batchreplayd" ./cmd/batchreplayd
    go build -o "$scratch/batchcompare" ./cmd/batchcompare
)
"$repo/backend/testing/batch_replay/with-metered-postgres.sh" "$go_root/scripts/with-firestore.sh" /bin/bash -c '
    set -euo pipefail
    cd "$REPLAY_ROOT/backend"
    launcher="$REPLAY_TEMP/candidate"
    printf "#!/bin/bash\nexec %q --database %q --fixtures %q --firestore-seed %q \"\$@\"\n" \
        "$REPLAY_TEMP/batchreplayd" "$TEST_DATABASE_URL" "$PWD/testing/batch_replay/fixtures" "$FIRESTORE_EMULATOR_HOST" >"$launcher"
    chmod +x "$launcher"
    if [[ ${1:-} == --go-aa && $# == 1 ]]; then
        exec /usr/bin/env -i PATH=/usr/bin:/bin PYTHONPATH="$PWD" PYTHONNOUSERSITE=1 \
            .venv/bin/python ../backend-go/cmd/batchreplayd/aa.py "$launcher" "$REPLAY_TEMP/batchcompare"
    fi
    comparator="$REPLAY_TEMP/batchcompare"
    if [[ -n ${REPLAY_REPORT:-} ]]; then
        report="$(cd "$REPLAY_REPORT" && pwd -P)"
        if git -C "$report" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
            echo "REPLAY_REPORT must be outside Git worktrees" >&2
            exit 2
        fi
        wrapper="$REPLAY_TEMP/compare-with-details"
        printf "#!/bin/bash\nexec %q %q %q %q \"\$@\"\n" \
            "$PWD/.venv/bin/python" "$REPLAY_ROOT/backend-go/cmd/batchreplayd/details.py" \
            "$comparator" "$report" >"$wrapper"
        chmod +x "$wrapper"
        comparator="$wrapper"
    fi
    export BATCH_REPLAY_EMULATOR="$FIRESTORE_EMULATOR_HOST"
    if [[ ${1:-} == --final ]]; then shift; fi
    exec ./testing/batch_replay/run.sh --candidate "$launcher" --comparator "$comparator" --final "$@"
' bash "$@"
