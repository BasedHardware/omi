#!/usr/bin/env bash
# Run from a checkout with backend/.venv and the cached Firestore emulator.
set -eo pipefail
cd "$(dirname "$0")/../.."
source ~/.local/omi-env.sh
set -u
if [[ ${1:-} != --stores-ready ]]; then
    # Never inherit a production project, provider key or database endpoint.
    exec env -i HOME="$HOME" PATH="$PATH" LC_ALL=C.UTF-8 \
        ./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/parity/run.sh --stores-ready
fi
[[ $REDIS_TEST_ADDR == 127.0.0.1:* && $TEST_DATABASE_URL == postgres://postgres@127.0.0.1:* ]]
out=$(mktemp -d "${TMPDIR:-/tmp}/parity-3.XXXXXXXX")
echo "Reports and logs in $out"
pids=()
cleanup() {
    if ((${#pids[@]})); then
        kill "${pids[@]}" 2>/dev/null || true
        wait || true
    fi
    rm -f "$out"/{jwks,cases,apid,apiddiff,gatewayd}
}
trap cleanup EXIT
trap 'exit 130' INT TERM
python=../backend/.venv/bin/python
"$python" - <<'PY'
import socket
for port in [8080, 8081, 9090, 9091, 18080, 18081, 18085, 18089]:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', port))
PY
go build -o "$out/" ./cmd/apid ./cmd/apiddiff ./cmd/gatewayd
"$out/apid" --dump-routes --mode=all >"$out/all"
export FIRESTORE_EMULATOR_HOST=127.0.0.1:18085 FIRESTORE_PROJECT=demo-parity
export GOOGLE_CLOUD_PROJECT=demo-parity GCLOUD_PROJECT=demo-parity FIREBASE_PROJECT_ID=demo-parity
export FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:19099 OMI_HARNESS_INSTANCE=parity
export GCE_METADATA_HOST=127.0.0.1:1 GCE_METADATA_IP=127.0.0.1:1
export HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=127.0.0.1,localhost
export REDIS_DB_HOST=127.0.0.1 REDIS_DB_PORT="${REDIS_TEST_ADDR##*:}" REDIS_DB_PASSWORD="$REDIS_TEST_PASSWORD"
export APID_DATABASE_URL="$TEST_DATABASE_URL" APID_FIREBASE_JWKS_FILE="$out/jwks"
export ENCRYPTION_SECRET=synthetic-fallback-secret-0123456789abcdef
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
jars=("$HOME"/.cache/firebase/emulators/cloud-firestore-emulator-*.jar)
java -jar "${jars[-1]}" --host 127.0.0.1 --port 18085 >"$out/firestore.log" 2>&1 &
pids+=("$!")
wait_port 18085 "$!" "$out/firestore.log"
"$python" scripts/parity/seed.py "$out"
"$out/apid" --mode=all --allowlist="$(cat "$out/units")" >"$out/apid.log" 2>&1 &
pids+=("$!")
wait_port 8080 "$!" "$out/apid.log"
export OPENAI_API_KEY=sk-test-not-real OPENAI_BASE_URL=http://127.0.0.1:18089/v1
"$out/gatewayd" >"$out/gatewayd.log" 2>&1 &
pids+=("$!")
wait_port 8081 "$!" "$out/gatewayd.log"
start_python() {
    cd ../backend
    exec .venv/bin/python -c 'import sys, uvicorn
from testing.hermetic_network import block_outbound_network
with block_outbound_network():
    uvicorn.run(sys.argv[1]+":app", host="127.0.0.1", port=int(sys.argv[2]), loop="asyncio")' "$@"
}
start_python llm_gateway.main 18081 >"$out/python-gateway.log" 2>&1 &
pids+=("$!")
wait_port 18081 "$!" "$out/python-gateway.log"
PROVIDER_MODE=offline SONIOX_API_KEY=sk-test-not-real start_python main 18080 >"$out/python-api.log" 2>&1 &
pids+=("$!")
wait_port 18080 "$!" "$out/python-api.log"
status=0
"$python" scripts/parity/gateway.py >"$out/gateway.json" || status=1
"$out/apiddiff" --manifest "$out/manifest" --cases "$out/cases" --require-coverage \
    --python-base http://127.0.0.1:18080 --go-base http://127.0.0.1:8080 \
    --timeout 10s --json-out "$out/api.json" | tee "$out/routes.txt" || status=$?
"$python" scripts/parity/check.py "$out" || status=2
exit "$status"
