#!/usr/bin/env bash
# Run from a checkout with backend/.venv and the cached Firestore emulator.
# --maintenance-notice repeats cohort 1 with a synthetic macOS banner rule.
# The default run leaves the flag store unconfigured and exercises the inactive policy.
set -eo pipefail
cd "$(dirname "$0")/../.."
source ~/.local/omi-env.sh
set -u
case ${1:---all} in
    --all)
        status=0
        for cohort in 1 2 3; do
            ./scripts/parity/run.sh --cohort "$cohort" || status=$?
        done
        exit "$status" ;;
    --maintenance-notice)
        export PARITY_MAINTENANCE_NOTICE=1
        exec ./scripts/parity/run.sh --cohort 1 ;;
    --cohort)
        [[ ${2:-} =~ ^[123456]$ ]] || exit 2
        exec env -i HOME="$HOME" PATH="$PATH" LC_ALL=C.UTF-8 COHORT="$2" REVIEW_SURFACE_MODE="${REVIEW_SURFACE_MODE:-off}" \
            PARITY_MAINTENANCE_NOTICE="${PARITY_MAINTENANCE_NOTICE:-0}" \
            ./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/parity/run.sh --stores-ready ;;
    --stores-ready) ;;
    *) echo "Usage: $0 [--all | --cohort 1|2|3|4|5|6 | --maintenance-notice]" >&2; exit 2 ;;
esac
[[ $REDIS_TEST_ADDR == 127.0.0.1:* && $TEST_DATABASE_URL == postgres://postgres@127.0.0.1:* ]]
out=$(mktemp -d "${TMPDIR:-/tmp}/parity-$COHORT.XXXXXXXX")
echo "Reports and logs in $out"
pids=()
cleanup() {
    if ((${#pids[@]})); then
        kill "${pids[@]}" 2>/dev/null || true
        wait || true
    fi
    rm -f "$out"/{jwks,cases,replay-auth,record-auth,probe-auth,worker.test,writes.test,apid,apiddiff,gatewayd}
}
trap cleanup EXIT
trap 'exit 130' INT TERM
python=../backend/.venv/bin/python
"$python" - <<'PY'
import socket
for port in [18102, 18104, 18103, 18105, 18080, 18081, 18085, 18089, 19099]:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', port))
PY
go build -o "$out/" ./cmd/apiddiff ./cmd/gatewayd
go build -tags apidfixture -o "$out/" ./cmd/apid
"$out/apid" --dump-routes --mode=all >"$out/all"
export PARITY_DIR="$out" ADMIN_KEY=demo-admin-parity-only STT_SERVICE_MODELS=parakeet
export GATEWAYD_LISTEN_ADDR=127.0.0.1:18104 GATEWAYD_OPS_ADDR=127.0.0.1:18105
export FIRESTORE_EMULATOR_HOST=127.0.0.1:18085 FIRESTORE_PROJECT=demo-parity
if [[ ${PARITY_MAINTENANCE_NOTICE:-0} == 1 || $COHORT == 6 ]]; then
    export OMI_FLAGS_FIRESTORE_PROJECT="$FIRESTORE_PROJECT" OMI_FLAGS_FIRESTORE_DATABASE=parity-flags
fi
export GOOGLE_CLOUD_PROJECT=demo-parity GCLOUD_PROJECT=demo-parity FIREBASE_PROJECT_ID=demo-parity
export FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:19099 OMI_HARNESS_INSTANCE=parity
export GCE_METADATA_HOST=127.0.0.1:1 GCE_METADATA_IP=127.0.0.1:1
export HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost
export REDIS_DB_HOST=127.0.0.1 REDIS_DB_PORT="${REDIS_TEST_ADDR##*:}" REDIS_DB_PASSWORD="$REDIS_TEST_PASSWORD"
export APID_DATABASE_URL="$TEST_DATABASE_URL" APID_FIREBASE_JWKS_FILE="$out/jwks"
export ENCRYPTION_SECRET=synthetic-fallback-secret-0123456789abcdef
# Production serves the conversation list cursor at lever 100 (SCA-9191 capture-poll parity).
export FIRESTORE_READ_LEVERS='{"conversation_list_cursor": 100}'
export GATEWAYD_LOG_SALT=0123456789abcdef LLM_GATEWAY_IDEMPOTENCY_CUSTOMER_PROJECT=demo-parity
export LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT=local OMI_LLM_GATEWAY_SERVICE_TOKEN=fake-parity-token
export LLM_GATEWAY_ACCOUNTING_ENABLED=false
wait_port() {
    local port=$1 pid=$2 log=$3
    for _ in {1..600}; do
        kill -0 "$pid" 2>/dev/null || break
        if (echo >/dev/tcp/127.0.0.1/"$port") 2>/dev/null; then return; fi
        sleep .2
    done
    tail -30 "$log" >&2
    exit 2
}
export CI=true FIREBASE_CLI_DISABLE_UPDATE_CHECK=true
cat >"$out/firebase.json" <<'JSON'
{"emulators":{"auth":{"host":"127.0.0.1","port":19099},"firestore":{"host":"127.0.0.1","port":18085},"ui":{"enabled":false}}}
JSON
(cd "$out" && exec firebase emulators:start --only auth,firestore --project demo-parity) >"$out/firebase.log" 2>&1 &
pids+=("$!")
wait_port 18085 "$!" "$out/firebase.log"
wait_port 19099 "$!" "$out/firebase.log"
mode=read-only
case $COHORT in
    1) units=edge,updates,appscatalog,desktop ;;
    2) units=goals,folders,conversations,entitlements,memories,chat-sessions,insights,review,staged-tasks,users,telemetry ;;
    3) mode=all ;;
    5|6) mode=all; export OMI_ENV_STAGE=local
       DATABASE_URL="$TEST_DATABASE_URL" go run ./cmd/workerd migrate ;;
    4) mode=all; export OMI_ENV_STAGE=local
       DATABASE_URL="$TEST_DATABASE_URL" go run ./cmd/workerd migrate
       export GO_BATCH_SESSION_EDGE_KEY=parity-only-session-edge-0123456789 GO_BATCH_WORKERD_AUDIENCE=parity-local
       go test -tags apidfixture -c -o "$out/worker.test" ./cmd/workerd
       "$out/worker.test" -test.run '^TestParityStatus$' >"$out/worker.log" 2>&1 &
       pids+=("$!")
       for _ in {1..100}; do
           [[ -s $out/worker.url ]] && break
           kill -0 "$!" 2>/dev/null || break
           sleep .1
       done
       [[ -s $out/worker.url ]] || { cat "$out/worker.log"; exit 2; }
       export GO_BATCH_WORKERD_URL="$(cat "$out/worker.url")" SSL_CERT_FILE="$out/worker.pem" ;;
esac
if [[ $mode == read-only ]]; then
    "$out/apid" --dump-routes --mode="$mode" --allowlist="$units" >"$out/manifest"
    echo "$units" >"$out/units"
fi
"$python" scripts/parity/seed.py
if [[ $COHORT == 6 ]]; then
    export GO_BATCH_SESSION_UID_ALLOWLIST=parity-local-protected
    go test -tags apidfixture -c -o "$out/writes.test" ./cmd/apid
    "$out/writes.test" -test.run '^TestParityWrites$' >"$out/apid.log" 2>&1 &
else
    "$out/apid" --listen=127.0.0.1:18102 --ops-listen=127.0.0.1:18103 --mode="$mode" --allowlist="$(cat "$out/units")" >"$out/apid.log" 2>&1 &
fi
pids+=("$!")
wait_port 18102 "$!" "$out/apid.log"
export OPENAI_API_KEY=sk-test-not-real OPENAI_BASE_URL=http://127.0.0.1:18089/v1
if [[ $COHORT == 3 ]]; then
    "$out/gatewayd" >"$out/gatewayd.log" 2>&1 &
    pids+=("$!")
    wait_port 18104 "$!" "$out/gatewayd.log"
fi
start_python() {
    cd ../backend
    exec .venv/bin/python -c 'import os, sys, uvicorn
from testing.hermetic_network import block_outbound_network
with block_outbound_network():
    if os.environ["COHORT"] == "4":
        from utils.batch_pipeline import go_session
        go_session.fetch_id_token = lambda request, audience: "parity-local-workerd" if audience == "parity-local" else None
    app = sys.argv[1]+":app"
    if os.environ["COHORT"] == "6":
        from main import app as api
        from utils.other.endpoints import cached
        async def app(scope, receive, send):
            if scope["type"] == "http":
                cached.clear()
            await api(scope, receive, send)
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[2]), loop="asyncio")' "$@"
}
if [[ $COHORT == 3 ]]; then
    start_python llm_gateway.main 18081 >"$out/python-gateway.log" 2>&1 &
    pids+=("$!")
    wait_port 18081 "$!" "$out/python-gateway.log"
fi
PROVIDER_MODE=offline SONIOX_API_KEY=sk-test-not-real start_python main 18080 >"$out/python-api.log" 2>&1 &
pids+=("$!")
wait_port 18080 "$!" "$out/python-api.log"
if [[ $COHORT == 4 ]]; then
    "$python" scripts/parity/generated.py
elif [[ $COHORT == 5 || $COHORT == 6 ]]; then
    "$python" scripts/parity/writes.py
    exit 0
fi
status=0
if [[ $COHORT == 3 ]]; then
    "$python" scripts/parity/gateway.py >"$out/gateway.json" || exit 2
fi
"$out/apiddiff" --manifest "$out/manifest" --cases "$out/cases" --require-coverage \
    --python-base http://127.0.0.1:18080 --go-base http://127.0.0.1:18102 \
    --timeout 10s --json-out "$out/api.json" | tee "$out/routes.txt" || status=$?
if (( status > 1 )); then exit "$status"; fi
# Preserve strict mismatches in api.json. Fail on any unclassified difference.
"$python" scripts/parity/check.py "$out"
