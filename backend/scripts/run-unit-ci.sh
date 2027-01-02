#!/usr/bin/env bash
# Run the full backend unit-test contract used by GitHub Actions.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$BACKEND_DIR"

usage() {
  echo "usage: $0 [--all | --changed-files <repo-relative-path-list> [--rotation <k>/<n>]] [--shard <total>/<index>]" >&2
  exit 2
}

mode=""
changed_files_arg=""
shard_spec=""
rotation_spec=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --all)
      [ -z "$mode" ] || usage
      mode="--all"
      ;;
    --changed-files)
      [ -z "$mode" ] && [ "$#" -ge 2 ] && [ -f "$2" ] || usage
      mode="--changed-files"
      changed_files_arg="$2"
      shift
      ;;
    --shard)
      [ "$#" -ge 2 ] || usage
      shard_spec="$2"
      shift
      ;;
    --rotation)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^[0-9]+/[0-9]+$ ]] || usage
      rotation_spec="$2"
      shift
      ;;
    *)
      usage
      ;;
  esac
  shift
done
[ -n "$mode" ] || usage
# A rotating full-suite slice only widens a changed-files selection.
[ -z "$rotation_spec" ] || [ "$mode" = "--changed-files" ] || usage

# Sharding: the suite's historical bottleneck was per-file pytest process startup
# (measured 2026-09-10, run 34430370667: 1126 files, one session each, 19m18s of a
# 21m53s run, while only two files exceeded 4.5s of test time). test.sh now uses
# scripts/check_module_stub_pollution.py --print-isolate-set to isolate mutating
# offenders into their own processes and runs the clean complement in bounded
# chunks (BACKEND_PYTEST_BATCH_CHUNK, default 60; BACKEND_PYTEST_PARALLEL_SESSION=0
# restores per-file isolation). CI fans the SAME selection out to N parallel jobs;
# each shard computes the same deterministic partition of the sorted file list, so
# the union of the shards is exactly the full selection. Files are dealt
# heaviest-first to the least loaded shard using measured per-file WALL weights
# (backend_unit_shard_weights.tsv; unlisted files weigh DEFAULT_WEIGHT);
# each shard's slice keeps that deal order, so test.sh's worker slots run a
# longest-processing-time schedule instead of launching heavy files late in
# alphabetical order (PR #23767: round-robin left shard walls 433-754s; the
# 2026-10-27 rebuild prices import/collection startup, which the old
# pytest-time table missed on a 183s and a 130s file). Without weights every
# file ties and the deal is round-robin.
shard_total=0
shard_index=0
if [ -n "$shard_spec" ]; then
  case "$shard_spec" in
    */*) ;;
    *) usage ;;
  esac
  shard_total="${shard_spec%%/*}"
  shard_index="${shard_spec##*/}"
  [[ "$shard_total" =~ ^[0-9]+$ ]] && [ "$shard_total" -ge 1 ] || usage
  [[ "$shard_index" =~ ^[0-9]+$ ]] && [ "$shard_index" -ge 1 ] && [ "$shard_index" -le "$shard_total" ] || usage
fi

PYTHON_BIN="${PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
  if [ -x .venv/bin/python ]; then
    PYTHON_BIN=.venv/bin/python
  else
    PYTHON_BIN=python3
  fi
fi

selected_tests="$(mktemp "${TMPDIR:-/tmp}/omi-backend-unit-tests.XXXXXX")"
selection_reason="$(mktemp "${TMPDIR:-/tmp}/omi-backend-unit-tests-reason.XXXXXX")"
trap 'rm -f "$selected_tests" "$selection_reason"' EXIT

selector_args=(--output "$selected_tests" --reason-output "$selection_reason")
if [ "$mode" = "--all" ]; then
  selector_args+=(--all)
else
  selector_args+=(--changed-files "$changed_files_arg")
  if [ -n "$rotation_spec" ]; then
    selector_args+=(--rotation "$rotation_spec")
  fi
fi
"$PYTHON_BIN" scripts/select_backend_unit_tests.py "${selector_args[@]}"

shard_note=""
# Decide the type-check boundary once, BEFORE the deal, so the deal reserves
# shard 1's capacity exactly when shard 1 will actually pay the check (a
# changed-files run whose paths do not affect the typed boundary typechecks
# nowhere and must not hand shard 1's capacity to its siblings).
will_typecheck=1
if [ "$mode" != "--all" ] && [ "${BACKEND_UNIT_FORCE_TYPECHECK:-0}" != "1" ] && ! "$SCRIPT_DIR/needs-typecheck.sh" "$changed_files_arg"; then
  will_typecheck=0
fi
if [ "$shard_total" -ge 2 ]; then
  full_count="$(wc -l < "$selected_tests" | tr -d ' ')"
  sliced="$(mktemp "${TMPDIR:-/tmp}/omi-backend-unit-tests-shard.XXXXXX")"
  will_typecheck_text=false
  if [ "$will_typecheck" -eq 1 ]; then
    will_typecheck_text=true
  fi
  # One-based shard labels; ties break on fewest files, then lowest shard.
  "$PYTHON_BIN" scripts/backend_unit_sharding.py \
    --selection "$selected_tests" \
    --weights "$SCRIPT_DIR/backend_unit_shard_weights.tsv" \
    --partition "$shard_total/$shard_index" \
    --will-typecheck "$will_typecheck_text" \
    >"$sliced"
  mv "$sliced" "$selected_tests"
  shard_note=" (shard ${shard_index}/${shard_total}: $(wc -l < "$selected_tests" | tr -d ' ') of ${full_count} files)"
fi

selected_count="$(wc -l < "$selected_tests" | tr -d ' ')"
reason="$(cat "$selection_reason")"

# Preflight runs in every shard: it is seconds of work, and keeping the
# runner's phases identical across shards means a shard cannot silently lose
# a guard its siblings ran. The full-tree type check is different: it is
# deterministic over the identical checkout every shard sees, so when CI fans
# out only shard 1 pays its ~90s; its failure still fails the whole workflow
# run for that commit exactly as before (2026-10-27: six shards each paid
# ~99s of pre-test wall for the same pyright result, ~8m of runner time per
# main commit and ~99s of every shard's 720s budget).
PYTHON="$PYTHON_BIN" bash test-preflight.sh
if [ "$will_typecheck" -eq 1 ]; then
  if [ "$shard_total" -lt 2 ] || [ "$shard_index" -eq 1 ]; then
    PYTHON="$PYTHON_BIN" bash scripts/typecheck.sh
  else
    echo "Skipping backend type check on shard ${shard_index}/${shard_total}: shard 1 runs it for this commit."
  fi
else
  echo "Skipping backend type check: changed paths do not affect the typed boundary."
fi

if [ "$selected_count" -eq 0 ]; then
  echo "No backend unit tests selected${shard_note}: $reason"
  exit 0
fi

echo "Selected $selected_count backend unit test file(s)${shard_note}: $reason"
export BACKEND_FAST_UNIT_WARN_SECONDS="0.1"
export BACKEND_FAST_UNIT_FAIL_SECONDS="1.0"
# Every event but pull_request (BACKEND_UNIT_TIMING_ENFORCE=0 from the workflow):
# report CPU overruns as warnings instead of failing; test.sh does the same for
# the per-file wall. pull_request runs keep both limits.
if [ "${BACKEND_UNIT_TIMING_ENFORCE:-1}" = "0" ]; then
  export BACKEND_FAST_UNIT_FAIL_SECONDS="inf"
  echo "Backend unit timing guards report only on this run (BACKEND_UNIT_TIMING_ENFORCE=0); pull_request runs enforce them."
fi
export BACKEND_PYTEST_FILE_ISOLATION="1"
export BACKEND_PYTEST_MARK_EXPR="not integration and not slow"
export BACKEND_PYTEST_XDIST="auto"
export BACKEND_PYTEST_WORKERS="${BACKEND_PYTEST_WORKERS:-auto}"
export PYTHON="$PYTHON_BIN"

timing_dir="$(mktemp -d "${TMPDIR:-/tmp}/omi-backend-unit-timing.XXXXXX")"
trap 'rm -f "$selected_tests" "$selection_reason"; rm -rf "$timing_dir"' EXIT
status=0
# Pytest queues timing overruns and preserves the ordinary suite result.
BACKEND_UNIT_TIMING_RECHECK_DIR="$timing_dir" BACKEND_UNIT_TIMING_RESULT="" \
  BACKEND_UNIT_TEST_FILE_LIST="$selected_tests" bash test.sh || status=$?

# Wait until all shard workers have exited before measuring each node on its own.
for timing_report in "$timing_dir"/*.tsv; do
  [ -f "$timing_report" ] || continue
  while IFS=$'\t' read -r cpu1 nodeid; do
    echo "Confirming backend unit timing overrun: $nodeid (${cpu1}s CPU)"
    result="$timing_dir/recheck"
    # An isolated pytest process can still share its CPU cache and memory bandwidth
    # with other work. Require two isolated overruns at the same budget to fail.
    for attempt in 1 2; do
      rm -f "$result"
      recheck_status=0
      BACKEND_UNIT_TIMING_RECHECK_DIR="" BACKEND_UNIT_TIMING_RESULT="$result" \
        BACKEND_UNIT_TEST_FILE_LIST="" BACKEND_PYTEST_PARALLEL_SESSION=0 BACKEND_PYTEST_WORKERS=1 \
        bash test.sh "$nodeid" || recheck_status=$?
      # The report exists only for a passing test, even if the CPU guard failed.
      if ! { [ -s "$result" ] && IFS=$'\t' read -r recheck_cpu rechecked_node < "$result" && [ "$rechecked_node" = "$nodeid" ]; }; then
        echo "::error title=Backend unit timing recheck missing::$nodeid did not produce a measurement from a passing test"
        status=1
        break
      fi
      if [ "$recheck_status" -eq 0 ]; then
        echo "::warning title=Backend unit timing overrun cleared::$nodeid measured ${cpu1}s CPU initially and ${recheck_cpu}s in isolation"
        printf 'FLAKE-LEDGER timing-guard %s %s %s\n' "$nodeid" "$cpu1" "$recheck_cpu"
        break
      fi
      if [ "$recheck_status" -ne 1 ]; then
        status=1
        break
      fi
      if [ "$attempt" -eq 1 ]; then
        first_isolated_cpu="$recheck_cpu"
        echo "First isolated measurement for $nodeid was ${first_isolated_cpu}s CPU. Measuring once more."
      else
        echo "::error::Backend fast unit duration guard failures: $nodeid exceeded the ${BACKEND_FAST_UNIT_FAIL_SECONDS}s CPU limit twice in isolation (${first_isolated_cpu}s and ${recheck_cpu}s)"
        status=1
      fi
    done
  done < "$timing_report"
done
exit "$status"
