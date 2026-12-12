#!/usr/bin/env bash
# Run from backend-go after installing backend's locked Python environment.
set -eo pipefail
source ~/.local/omi-env.sh
set -u
cd "$(dirname "$0")/../.."
root=$PWD
python=$root/../backend/.venv/bin/python
[[ -x $python ]] || { echo "Run ../backend/scripts/sync-python-deps.sh first" >&2; exit 2; }
out=${1:-$(mktemp -d)/parity-2.json}
work=$(mktemp -d)
pids=()
cleanup() {
    for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
    wait || true
    rm -rf -- "$work"
}
trap cleanup EXIT
units=goals,folders,conversations,entitlements,memories,chat-sessions,insights,review,staged-tasks,users,telemetry
go build -o "$work/" ./cmd/apid ./cmd/apiddiff
# Never attach to an existing database or inherit a provider configuration.
for port in 18089 19099 16389 18101 18102 18103; do
    if (: >/dev/tcp/127.0.0.1/"$port") 2>/dev/null; then
        echo "Parity requires free port $port" >&2
        exit 2
    fi
done
export CI=true FIREBASE_CLI_DISABLE_UPDATE_CHECK=true
export HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 NO_PROXY=localhost,127.0.0.1
cat >"$work/firebase.json" <<'JSON'
{"emulators":{"auth":{"host":"127.0.0.1","port":19099},"firestore":{"host":"127.0.0.1","port":18089},"ui":{"enabled":false}}}
JSON
(cd "$work" && exec firebase emulators:start --only auth,firestore --project demo-parity) >"$work/firebase.log" 2>&1 &
pids+=("$!")
redis-server --bind 127.0.0.1 --port 16389 --dir "$work" --save '' >"$work/redis.log" 2>&1 &
pids+=("$!")
ready() {
    for _ in {1..120}; do
        if [[ -f "$work/$1.log" ]] && grep -q "$2" "$work/$1.log"; then return; fi
        if ! kill -0 "$3" 2>/dev/null; then break; fi
        sleep 1
    done
    tail -40 "$work/$1.log" >&2
    exit 2
}
ready firebase 'All emulators ready' "${pids[0]}"
ready redis 'Ready to accept connections' "${pids[1]}"
local_env=(env -i PATH="$PATH" HOME="$work" OMI_HARNESS_INSTANCE=parity PROVIDER_MODE=offline
    FIRESTORE_EMULATOR_HOST=127.0.0.1:18089 FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:19099
    FIRESTORE_PROJECT=demo-parity FIREBASE_PROJECT_ID=demo-parity GOOGLE_CLOUD_PROJECT=demo-parity
    REDIS_DB_HOST=127.0.0.1 REDIS_DB_PORT=16389 ENCRYPTION_SECRET=00000000000000000000000000000000
    ADMIN_KEY=demo-admin-parity-only REVIEW_SURFACE_MODE="${REVIEW_SURFACE_MODE:-off}"
    HTTP_PROXY="$HTTP_PROXY" HTTPS_PROXY="$HTTPS_PROXY" NO_PROXY="$NO_PROXY"
    GCE_METADATA_HOST=127.0.0.1:1 PARITY_DIR="$work")
apid=("${local_env[@]}" APID_FIREBASE_JWKS_FILE="$work/jwks" "$work/apid" --mode=read-only --allowlist="$units")
"${apid[@]}" --dump-routes >"$work/routes"
"${local_env[@]}" "$python" scripts/parity/seed.py
(cd ../backend && exec "${local_env[@]}" STT_SERVICE_MODELS=parakeet OPENAI_API_KEY=sk-test-not-real \
    "$python" -m uvicorn main:app --host 127.0.0.1 --port 18101 --loop asyncio) >"$work/python.log" 2>&1 &
pids+=("$!")
"${apid[@]}" --listen=127.0.0.1:18102 --ops-listen=127.0.0.1:18103 >"$work/go.log" 2>&1 &
pids+=("$!")
ready go 'apid listening' "${pids[3]}"
ready python 'Uvicorn running' "${pids[2]}"
echo "Strict results in $out"
status=0
"$work/apiddiff" --require-coverage --manifest "$work/routes" --cases "$work/cases" \
    --python-base http://127.0.0.1:18101 --go-base http://127.0.0.1:18102 \
    --concurrency 3 --timeout 10s --json-out "$out" || status=$?
if (( status < 2 )); then
    "${local_env[@]}" "$python" scripts/parity/check_times.py "$out"
fi
exit "$status"
