#!/usr/bin/env bash
# Run from backend-go. Pass Docker build options (for example a build_ca secret) as arguments.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
routes=cmd/apid/testdata/routes.jsonl
# The read allowlist: every unit with a mountable route in the pinned inventory.
reads=$(python3 -c 'import json, sys; print(",".join(sorted({r["unit"] for r in map(json.loads, open(sys.argv[1])) if r["mountable_in_mode"]})))' "$routes")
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
python3 - "$work" "$reads" "$routes" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
all_routes, inventory, selected = [
    json.loads((root / f"{name}.json").read_bytes())
    for name in ("all", "inventory", "selected")
]
pinned = [json.loads(line) for line in Path(sys.argv[3]).read_text().splitlines()]
assert inventory == pinned, "read-only dump differs from " + sys.argv[3]
assert len(all_routes) == len(inventory) == len({(row["method"], row["path"]) for row in inventory})
assert inventory == sorted(inventory, key=lambda r: (r["unit"], r["method"], r["path"]))
assert all_routes == [dict(row, mountable_in_mode=True) for row in inventory]
names = set(sys.argv[2].split(","))
assert selected == [r for r in inventory if r["unit"] in names]
mounted = [r for r in inventory if r["mountable_in_mode"]]
assert {r["unit"] for r in mounted} == names
reads = [r for r in inventory if r["effect"] in ("pure_read", "read_with_cache")]
assert mounted == [r for r in reads if r["auth_activity"] == "read_only"]
units = len({r["unit"] for r in inventory})
read_gets = sum(r["method"] == "GET" for r in reads)
mounted_gets = sum(r["method"] == "GET" for r in mounted)
print(f"{units} units, {len(inventory)} unique routes, {len(reads)} read handlers ({read_gets} GET), "
      f"{len(mounted)} mountable reads ({mounted_gets} GET) across {len(names)} units, 3 byte-identical dumps")
PY
