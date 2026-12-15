#!/usr/bin/env bash
# Run from backend-go. Pass Docker build options (for example a build_ca secret) as arguments.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
reads=account-reads,action-items,appscatalog,chat-sessions,conversations,desktop,desktop-prompts,edge,entitlements,folders,goals,insights,mcp-metadata,memories,review,screen-frames,staged-tasks,synchttp-receipts-wait,synchttp-status-poll,task-presence,telemetry,updates,user-content,users
if [[ -n ${FIRESTORE_EMULATOR_HOST:-} && -n ${REDIS_TEST_ADDR:-} && -n ${TEST_DATABASE_URL:-} ]]; then
    go test -count=1 -v -run "^TestCombinedHTTP$" ./cmd/apid
fi
docker build "$@" -f Dockerfile.apid --iidfile "$work/image" .
image=$(cat "$work/image")
test "$(docker image inspect -f '{{.Config.User}}' "$image")" = 65532:65532
compare_manifest() {
    local name=$1
    shift
    go run ./cmd/apid --dump-routes "$@" >"$work/$name.json"
    docker run --rm --network none --read-only --user 65532:65532 "$image" \
        --dump-routes "$@" >"$work/$name.docker"
    cmp "$work/$name.json" "$work/$name.docker"
    sha256sum "$work/$name.json"
}
compare_manifest all --mode=all
compare_manifest inventory --mode=read-only
compare_manifest selected --mode=read-only --allowlist="$reads"
python3 - "$work" "$reads" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
all_routes, inventory, selected = [
    json.loads((root / f"{name}.json").read_bytes())
    for name in ("all", "inventory", "selected")
]
assert len(all_routes) == len(inventory) == 283
assert len({row["unit"] for row in inventory}) == 31
assert len({(row["method"], row["path"]) for row in inventory}) == 283
assert inventory == sorted(inventory, key=lambda r: (r["unit"], r["method"], r["path"]))
assert all_routes == [dict(row, mountable_in_mode=True) for row in inventory]
names = set(sys.argv[2].split(","))
assert selected == [r for r in inventory if r["unit"] in names]
mounted = [r for r in inventory if r["mountable_in_mode"]]
assert len(mounted) == 125
assert {r["unit"] for r in mounted} == names
reads = [r for r in inventory if r["effect"] in ("pure_read", "read_with_cache")]
assert len(reads) == 158
assert sum(r["method"] == "GET" for r in reads) == 141
assert mounted == [r for r in reads if r["auth_activity"] == "read_only"]
assert sum(r["method"] == "GET" for r in mounted) == 108
print("31 units, 283 unique routes, 158 read handlers (141 GET), 125 mountable reads (108 GET) across 24 units, 3 byte-identical dumps")
PY
