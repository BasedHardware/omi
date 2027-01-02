#!/usr/bin/env bash
# shared-state.sh [--oracle-gate[=EXEMPTIONS]] UNITS CASES [SERVER_ENV [BASELINE]]: compare Python
# and Go on the same seeded state. The gate also judges whether each route with cases is oracle_green.
# UNITS is a comma-separated apid allowlist. See internal/apiddiff/README.md for the files.
# Needs backend/.venv, redis-server, Postgres, firebase-tools and Java. Everything it starts is
# private to the run, synthetic and on loopback.
set -euo pipefail
cd "$(dirname "$0")/../.."
if [[ ${1:-} != --stores-ready ]]; then
    # Run from any directory: the files are resolved before the environment is cleared.
    gate=
    case ${1:-} in
        --oracle-gate) gate=on; shift ;;
        --oracle-gate=?*) gate=$(cd "$OLDPWD" && realpath "${1#*=}"); shift ;;
    esac
    [[ $# -ge 2 && $# -le 4 && $1 != -* ]] || { sed -n 2,6p "$0" >&2; exit 2; }
    args=("$gate" "$1")
    for file in "${@:2}"; do args+=("$(cd "$OLDPWD" && realpath "$file")"); done
    exec env -i HOME="$HOME" PATH="$PATH" TMPDIR="${TMPDIR:-/tmp}" LC_ALL=C.UTF-8 TEST_FIRESTORE_REQUIRED=1 \
        ./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/with-firestore.sh \
        ./scripts/parity/shared-state.sh --stores-ready "${args[@]}"
fi
gate=$2 units=$3 cases=$4 server_env=${5:-} baseline=${6:-}
python=../backend/.venv/bin/python
out=$(mktemp -d "${TMPDIR:-/tmp}/parity-shared.XXXXXXXX")
echo "Report and logs in $out"
pids=()
cleanup() {
    if ((${#pids[@]})); then
        kill "${pids[@]}" 2>/dev/null || true
        wait || true
    fi
    rm -f "$out"/{apid,apiddiff}
}
trap cleanup EXIT
trap 'exit 130' INT TERM
go build -o "$out/" ./cmd/apiddiff ./cmd/apid
read -r proxy go_port ops_port python_port < <("$python" -c '
import socket
held = [socket.create_server(("127.0.0.1", 0)) for _ in range(4)]
print(*(s.getsockname()[1] for s in held))')
"$out/apid" --dump-routes --stubs --mode=all --allowlist="$units" >"$out/manifest"

export REDIS_DB_HOST=127.0.0.1 REDIS_DB_PORT="${REDIS_TEST_ADDR##*:}" REDIS_DB_PASSWORD="$REDIS_TEST_PASSWORD"
extra=()
[[ -z $server_env ]] || extra+=(--server-env "$server_env")
[[ -z $baseline ]] || extra+=(--baseline "$baseline")
[[ -z $gate ]] || extra+=(--oracle-gate)
[[ -z $gate || $gate == on ]] || extra+=(--gate-exemptions "$gate")
# The harness starts first: it stores the baseline and then serves Firestore to both servers.
"$out/apiddiff" --shared-state --manifest "$out/manifest" --cases "$cases" --json-out "$out/report.json" \
    --python-base "http://127.0.0.1:$python_port" --go-base "http://127.0.0.1:$go_port" --timeout 30s \
    --firestore-emulator "$FIRESTORE_EMULATOR_HOST" --firestore-proxy "127.0.0.1:$proxy" \
    --firestore-project demo-parity-shared --redis "$REDIS_TEST_ADDR" \
    --ignore-documents 'conversation_recovery_state/*,lifecycle_alarm_scan/*' ${extra[@]+"${extra[@]}"} >"$out/routes.txt" &
harness=$!
pids+=("$harness")
until (echo >/dev/tcp/127.0.0.1/"$proxy") 2>/dev/null; do
    kill -0 "$harness" 2>/dev/null || { wait "$harness" || exit "$?"; exit 2; }
    sleep .1
done

export FIRESTORE_EMULATOR_HOST="127.0.0.1:$proxy" FIRESTORE_PROJECT=demo-parity-shared
export GOOGLE_CLOUD_PROJECT=$FIRESTORE_PROJECT GCLOUD_PROJECT=$FIRESTORE_PROJECT FIREBASE_PROJECT_ID=$FIRESTORE_PROJECT
export ADMIN_KEY=demo-admin-parity-only ADMIN_KEY_AUTH_ENABLED=true ENCRYPTION_SECRET=synthetic-fallback-secret-0123456789abcdef
export APID_DATABASE_URL="$TEST_DATABASE_URL" STT_SERVICE_MODELS=parakeet
export GCE_METADATA_HOST=127.0.0.1:1 GCE_METADATA_IP=127.0.0.1:1
export HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost
export PROVIDER_MODE=offline OPENAI_API_KEY=sk-test-not-real SONIOX_API_KEY=sk-test-not-real
# The file the harness checks kill switches against is the one both servers start with.
if [[ -n $server_env ]]; then
    while IFS= read -r -d '' variable; do export "${variable?}"; done < <("$python" -c '
import json, sys
for name, value in json.load(open(sys.argv[1])).items():
    print(f"{name}={value}", end="\0")' "$server_env")
fi
"$out/apid" --listen="127.0.0.1:$go_port" --ops-listen="127.0.0.1:$ops_port" --mode=all --allowlist="$units" >"$out/apid.log" 2>&1 &
pids+=("$!")
(
    cd ../backend
    exec .venv/bin/python -c 'import sys, uvicorn
from testing.hermetic_network import block_outbound_network
with block_outbound_network():
    uvicorn.run("main:app", host="127.0.0.1", port=int(sys.argv[1]), loop="asyncio")' "$python_port"
) >"$out/python-api.log" 2>&1 &
pids+=("$!")
status=0
wait "$harness" || status=$?
cat "$out/routes.txt"
if ((status == 1)); then
    "$python" -c '
import json, sys
for r in json.load(open(sys.argv[1]))["results"]:
    for diff in r.get("differences", []):
        print("case {}: {}".format(r["case"], diff))' "$out/report.json"
elif ((status > 1)); then
    tail -n 15 "$out/apid.log" "$out/python-api.log" >&2
fi
exit "$status"
