#!/usr/bin/env bash
# Run the `slow`-marked backend guardrails that `run-unit-ci.sh` excludes.
#
# `run-unit-ci.sh` runs `not integration and not slow`, which is right for the
# PR latency budget but left every codebase-grep guardrail in the repository
# executing nowhere. This lane runs exactly those tests, for the files listed in
# tests/slow_guardrail_manifest.txt, and nothing else.
#
# Deliberately NOT file-isolated: these are static scans that import little.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(dirname "$SCRIPT_DIR")"
cd "$BACKEND_DIR"

PYTHON_BIN="${PYTHON:-python}"
MANIFEST="tests/slow_guardrail_manifest.txt"

if [ ! -f "$MANIFEST" ]; then
  echo "FAIL: $MANIFEST is missing; the guardrail lane cannot silently run nothing." >&2
  exit 1
fi

files=()
while IFS= read -r line; do
  line="${line%%#*}"
  line="$(printf '%s' "$line" | tr -d '[:space:]')"
  [ -n "$line" ] || continue
  if [ ! -f "$line" ]; then
    echo "FAIL: $MANIFEST lists $line, which does not exist." >&2
    exit 1
  fi
  files+=("$line")
done < "$MANIFEST"

if [ "${#files[@]}" -eq 0 ]; then
  echo "FAIL: $MANIFEST selected no files; a lane that runs nothing passes for the wrong reason." >&2
  exit 1
fi

echo "Running slow-marked guardrails across ${#files[@]} file(s)."
# 1,170 seeded sweeps in one file were 370 s of a 466 s single-process lane (merge-group run 51148136636), so
# that file gets workers of its own beside the rest. Its xdist_group marks keep every seed of one rate in one
# worker, because the module fixture asserts on the sum over seeds. The other files stay in one session.
SWEEP=tests/unit/test_live_gate_replay.py
rest=()
sweep=()
for file in "${files[@]}"; do
  if [ "$file" = "$SWEEP" ]; then sweep+=("$file"); else rest+=("$file"); fi
done
if [ "${#sweep[@]}" -ne 1 ] || [ "${#rest[@]}" -eq 0 ]; then
  echo "FAIL: $MANIFEST must list $SWEEP once, beside other files." >&2
  exit 1
fi
run=("$PYTHON_BIN" -m pytest -q -p no:cacheprovider -m "slow and not integration")
sweep_log="$(mktemp)"
trap 'rm -f "$sweep_log"' EXIT
"${run[@]}" -n 3 --dist loadgroup "${sweep[@]}" >"$sweep_log" 2>&1 &
sweep_pid=$!
status=0
"${run[@]}" "${rest[@]}" || status=$?
wait "$sweep_pid" || status=$?
cat "$sweep_log"
exit "$status"
