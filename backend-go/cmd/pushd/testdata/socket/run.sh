#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../../.."
work=$(mktemp -d)
echo "Socket traces: $work/traces"
for bin in pushd listend; do
    dir="$PWD/cmd/$bin"
    printf '{"Replace":{"%s/socket_peer_test.go":"%s/testdata/socket/peer.go"}}' "$dir" "$dir" >"$work/overlay.json"
    CGO_ENABLED=1 go test -tags libopus -overlay "$work/overlay.json" -c -o "$work/$bin.test" "./cmd/$bin"
done

port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
export STORAGE_EMULATOR_HOST="http://127.0.0.1:$port"
fake-gcs-server -scheme http -host 127.0.0.1 -port "$port" -external-url "$STORAGE_EMULATOR_HOST" \
    -filesystem-root "$work/objects" >"$work/storage.log" 2>&1 &
gcs=$!
trap 'kill "$gcs" 2>/dev/null || true; wait "$gcs" || true' EXIT
unset REDIS_TEST_ADDR REDIS_TEST_PASSWORD TEST_DATABASE_URL FIRESTORE_EMULATOR_HOST
export TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1
scripts/with-postgres.sh scripts/with-redis.sh scripts/with-firestore.sh \
    ../backend/.venv/bin/python -Bu cmd/pushd/testdata/socket/compare.py "$work" "$@"
