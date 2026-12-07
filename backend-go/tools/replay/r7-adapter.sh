#!/usr/bin/env bash
set -euo pipefail

tool_dir=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$tool_dir/../../.." && pwd)
python="$repo/backend/.venv/bin/python"
go_cache=$(go env GOCACHE)
go_modules=$(go env GOMODCACHE)

# Own both emulator sessions and keep inherited credentials, config and
# proxies out of the replay. Firebase uses a disposable HOME and demo project.
work=$(mktemp -d "${TMPDIR:-/tmp}/omi-r7-tools.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/home"
# Firebase keeps its emulator JAR in this cache, separately from its login.
if [[ -z ${FIREBASE_EMULATORS_PATH:-} ]]; then
    export FIREBASE_EMULATORS_PATH="$HOME/.cache/firebase/emulators"
fi
env -i PATH="$PATH" HOME="$work/home" TMPDIR="${TMPDIR:-/tmp}" \
    JAVA_HOME="${JAVA_HOME:-}" FIREBASE_EMULATORS_PATH="$FIREBASE_EMULATORS_PATH" \
    GOCACHE="$go_cache" GOMODCACHE="$go_modules" GOMAXPROCS="${OMI_HEAVY_CPUS:-4}" \
    CI=1 TEST_FIRESTORE_REQUIRED=1 TIKTOKEN_CACHE_DIR="${TIKTOKEN_CACHE_DIR:-$work/tokenizers}" \
    bash -c '
        set -euo pipefail
        python=$1
        repo=$2
        shift 2
        "$python" -IB -c "import tiktoken; tiktoken.encoding_for_model(\"text-embedding-3-large\")"
        exec "$repo/backend-go/scripts/with-postgres.sh" "$repo/backend-go/scripts/with-firestore.sh" \
            "$python" -IB "$repo/backend/testing/finalization_replay/r7_adapter.py" "$@"
    ' bash "$python" "$repo" "$@"
