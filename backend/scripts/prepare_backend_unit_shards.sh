#!/usr/bin/env bash
# Resolve the changed paths once and choose a safe PR shard count before fanout.
set -euo pipefail

: "${GITHUB_OUTPUT:?}"
: "${RUNNER_TEMP:?}"

mode="${UNIT_MODE:?}"
max_shards=8
step_budget_seconds="${BACKEND_UNIT_STEP_BUDGET_SECONDS:-1200}"
target_fraction="${BACKEND_UNIT_SHARD_TARGET_FRACTION:-0.6}"
# Cores of the ubuntu-latest runner a shard runs on. This script runs on a
# one-core ubuntu-slim runner; until 2026-12-22 it planned with its own count,
# so every shard looked four times as long as it was.
worker_lanes=4
selection_dir="$RUNNER_TEMP/backend-unit-selection"
changed_files="$selection_dir/changed-files.txt"

emit() {
  printf 'mode=%s\nhas_changed_files=%s\nshard_count=%s\nshards=%s\nhistory_required=%s\n' \
    "$1" "$2" "$3" "$4" "$5" >> "$GITHUB_OUTPUT"
}

shards_json() {
  local count="$1" index values=""
  for ((index = 1; index <= count; index++)); do
    [ -z "$values" ] || values+=,
    values+="$index"
  done
  printf '[%s]' "$values"
}

if [[ "${APPLIES:-true}" != true ]]; then
  echo "Backend unit selection skipped because the suite does not apply."
  emit "$mode" false 1 '[1]' false
  exit 0
fi

mkdir -p "$selection_dir"

plan_shards() {
  python3 backend/scripts/backend_unit_sharding.py \
    --selection "$1" \
    --weights backend/scripts/backend_unit_shard_weights.tsv \
    --will-typecheck "$2" \
    --step-budget-seconds "$step_budget_seconds" \
    --target-fraction "$target_fraction" \
    --worker-lanes "$worker_lanes" \
    --max-shards "$max_shards" \
    --plan
}

plan_shard_count() {
  python3 -c 'import json, sys; print(json.load(sys.stdin)["shard_count"])'
}

case "$mode" in
  pr|merge_group)
    if [[ "$mode" == merge_group ]]; then
      base="${UNIT_GROUP_BASE:-}"
      head="${UNIT_GROUP_HEAD:-}"
      if ! [[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] || [ "$(git rev-parse HEAD)" != "$head" ]; then
        echo "::warning::merge-group base/head is unavailable or does not match the checkout; running the full suite."
        emit all false "$max_shards" "$(shards_json "$max_shards")" true
        exit 0
      fi
      if ! git cat-file -e "$base^{commit}" 2>/dev/null; then
        git fetch --no-tags origin "$base"
      fi
      ./scripts/changed-files "$base" "$head" > "$changed_files"
      echo "Resolved $(wc -l < "$changed_files" | tr -d ' ') changed paths from merge-group base $base to head $head."
    else
      : "${BASE_REF:?pull request base ref is required}"
      ./scripts/changed-files "origin/${BASE_REF}...HEAD" > "$changed_files"
      echo "Resolved $(wc -l < "$changed_files" | tr -d ' ') changed paths against origin/${BASE_REF}."
    fi

    shard_count="$max_shards"
    history_required=false
    selected_tests="$selection_dir/selected-tests.txt"
    reason_file="$selection_dir/selection-reason.txt"
    BACKEND_UNIT_GRAPH_SELECTION="${BACKEND_UNIT_GRAPH_SELECTION:-}" \
      python3 backend/scripts/select_backend_unit_tests.py \
        --changed-files "$changed_files" \
        --output "$selected_tests" \
        --reason-output "$reason_file"
    echo "Changed-path test selection: $(wc -l < "$selected_tests" | tr -d ' ') files ($(cat "$reason_file"))."
    if python3 - "$selected_tests" <<'PY'
from pathlib import Path
import sys

for relative in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    source = Path("backend") / relative
    if not source.is_file():
        continue
    text = source.read_text(encoding="utf-8")
    if "origin/main" in text or ("git" in text and any(word in text for word in ("show", "archive", "cat-file", "git_ref"))):
        print(f"History-dependent backend unit test: {relative}")
        raise SystemExit(0)
raise SystemExit(1)
PY
    then
      history_required=true
    fi

    will_typecheck=false
    if bash backend/scripts/needs-typecheck.sh "$changed_files"; then
      will_typecheck=true
    fi
    plan="$(plan_shards "$selected_tests" "$will_typecheck")"
    shard_count="$(plan_shard_count <<<"$plan")"
    echo "Changed-path shard plan: $plan"
    target_met="$(python3 -c 'import json, sys; print(str(json.load(sys.stdin)["target_met"]).lower())' <<<"$plan")"
    if [[ "$target_met" != true ]]; then
      # Name the numbers that actually drove the plan: the target is
      # budget x fraction, and both are env-tunable, so a hard-coded
      # sentence would lie the moment either moves.
      target_seconds="$(python3 -c 'import sys; print(f"{float(sys.argv[1]) * float(sys.argv[2]):.0f}")' "$step_budget_seconds" "$target_fraction")"
      warning="Estimated backend unit shard wall still exceeds the ${target_seconds}s sizing target at ${max_shards} shards; the existing ${step_budget_seconds}s gate remains authoritative."
      echo "::warning title=Backend unit shard estimate::$warning"
      if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
        printf '> **Warning:** %s\n\n' "$warning" >> "$GITHUB_STEP_SUMMARY"
      fi
    fi
    if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
      printf 'Backend unit changed-path plan: %s\n' "$plan" >> "$GITHUB_STEP_SUMMARY"
    fi
    emit "$mode" true "$shard_count" "$(shards_json "$shard_count")" "$history_required"
    ;;
  main)
    base="${UNIT_MAIN_BASE:-}"
    if [[ "$base" =~ ^[0-9a-f]{40}$ ]] && git merge-base --is-ancestor "$base" HEAD; then
      ./scripts/changed-files "$base" HEAD > "$changed_files"
      echo "Main selection uses $(wc -l < "$changed_files" | tr -d ' ') paths since last green $base, plus rotation ${UNIT_ROTATION:-none}."
      # The same selection run-unit-ci.sh makes in each shard. Main always type-checks.
      selected_tests="$selection_dir/selected-tests.txt"
      BACKEND_UNIT_GRAPH_SELECTION="${BACKEND_UNIT_GRAPH_SELECTION:-}" \
        python3 backend/scripts/select_backend_unit_tests.py \
          --changed-files "$changed_files" \
          --rotation "${UNIT_ROTATION:?main selection requires a rotation slice}" \
          --output "$selected_tests"
      plan="$(plan_shards "$selected_tests" true)"
      shard_count="$(plan_shard_count <<<"$plan")"
      echo "Main shard plan: $(wc -l < "$selected_tests" | tr -d ' ') files, $plan"
      emit main true "$shard_count" "$(shards_json "$shard_count")" true
    else
      echo "Last-green main base is no longer an ancestor; falling back to all tests."
      emit all false "$max_shards" "$(shards_json "$max_shards")" true
    fi
    ;;
  all)
    # Every shard pays about 75s of setup, so the full suite takes the smallest
    # count the measured weights allow, as a changed-path selection does.
    all_tests="$selection_dir/all-tests.txt"
    python3 backend/scripts/select_backend_unit_tests.py --all --output "$all_tests"
    plan="$(plan_shards "$all_tests" true)"
    shard_count="$(plan_shard_count <<<"$plan")"
    echo "Full backend unit selection: $(wc -l < "$all_tests" | tr -d ' ') files, shard plan: $plan"
    emit all false "$shard_count" "$(shards_json "$shard_count")" true
    ;;
  *)
    echo "FAIL: unknown backend unit plan mode '$mode'" >&2
    exit 2
    ;;
esac
