#!/usr/bin/env bash
# Run from backend-go. Always start private stores so the seed cannot overwrite local data.
set -euo pipefail
source ~/.local/omi-env.sh
export CI=true GOPROXY=off TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1
unset FIRESTORE_EMULATOR_HOST REDIS_TEST_ADDR
out=${1:-/tmp/parity-1.json}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
units=edge,updates,appscatalog,desktop
go build -o "$work/apid" ./cmd/apid
go build -o "$work/apiddiff" ./cmd/apiddiff
"$work/apid" --dump-routes --mode=read-only --allowlist="$units" > "$work/routes.json"
./scripts/with-firestore.sh ./scripts/with-redis.sh python3 scripts/parity/seed.py "$work" "$out" "$units"
