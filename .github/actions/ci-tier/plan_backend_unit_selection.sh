#!/usr/bin/env bash
# Decide how the backend unit shards select tests, once per workflow run, so
# every shard partitions the same selection.
#
#   mode=all      run the full suite (nightly, ci:full label, kill switch, or
#                 any lookup failure; also workflow_dispatch and non-main pushes)
#   mode=pr       pull request: changed files against the live base
#   mode=merge_group  merge group that edits no shell, lock or CI file:
#                 changed files from where the queue left main
#   mode=main     push to main: changed files since the last main push run of
#                 this workflow that succeeded, plus a rotating 1/8 slice of the
#                 full suite, so the whole suite still runs every ~8 pushes and
#                 the nightly full run stays the backstop
#
# Outputs (GITHUB_OUTPUT): mode, main_base, group_base, rotation,
# group_full_ci, reason.
# Rotation slice K is the count of green main push runs modulo N.
# Kill switches (repository variables, on unless set to 0/false/off):
#   BACKEND_UNIT_MAIN_SELECTION  -- off: main pushes run the full suite again
#   BACKEND_UNIT_GRAPH_SELECTION -- read by the selector itself
#   BACKEND_UNIT_MERGE_GROUP_FAST_LANE -- off: every in-scope merge group runs
#                                         the full suite again
set -euo pipefail

: "${GITHUB_OUTPUT:?}"
ROTATION_SLICES="${ROTATION_SLICES:-8}"
WORKFLOW_FILE="${WORKFLOW_FILE:-backend-unit-tests.yml}"

emit() {
  printf 'mode=%s\nmain_base=%s\ngroup_base=%s\nrotation=%s\ngroup_full_ci=%s\nreason=%s\n' \
    "$1" "${2:-}" "${5:-}" "${3:-}" "${6:-}" "$4" >> "$GITHUB_OUTPUT"
  echo "Backend unit plan: mode=$1 base=${2:-${5:-none}} rotation=${3:-none} full_ci=${6:-default} ($4)"
  exit 0
}

is_off() {
  case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]' | tr -d ' ')" in
    0 | false | off | no) return 0 ;;
    *) return 1 ;;
  esac
}

if [ -n "${NIGHTLY_MAIN_SHA:-}" ]; then
  emit all "" "" "nightly full run"
fi

case "${EVENT_NAME:-}" in
  merge_group)
    base="${MERGE_GROUP_BASE_SHA:-}"
    head="${MERGE_GROUP_HEAD_SHA:-}"
    base_ref="${MERGE_GROUP_BASE_REF:-}"
    case "$base_ref" in
      refs/heads/*) branch="${base_ref#refs/heads/}" ;;
      *) branch="$base_ref" ;;
    esac
    if ! [[ "$base" =~ ^[0-9a-f]{40}$ && "$head" =~ ^[0-9a-f]{40}$ ]] ||
       [ -z "$branch" ] ||
       [[ ! "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
      emit all "" "" "merge-group identity is incomplete; running full suite" "" true
    fi
    owner="${REPO%%/*}"
    name="${REPO#*/}"
    query='query($owner:String!, $name:String!, $branch:String!) {
      repository(owner:$owner, name:$name) {
        mergeQueue(branch:$branch) {
          entries(first:100) {
            nodes {
              baseCommit { oid }
              headCommit { oid }
              position
              pullRequest {
                number
                headRepository { nameWithOwner }
                labels(first:100) { nodes { name } pageInfo { hasNextPage } }
              }
            }
            pageInfo { hasNextPage }
          }
        }
      }
    }'
    if ! queue="$(gh api graphql -F owner="$owner" -F name="$name" -F branch="$branch" -f query="$query" 2>/dev/null)"; then
      emit all "" "" "merge-group PR labels could not be read; running full suite" "$base" true
    fi
    if ! decision="$(python3 -c '
import json
import sys

head, repo, base = sys.argv[1:]
payload = json.load(sys.stdin)
entries = payload["data"]["repository"]["mergeQueue"]["entries"]["nodes"]
if payload["data"]["repository"]["mergeQueue"]["entries"]["pageInfo"].get("hasNextPage"):
    raise SystemExit("merge-group queue entries exceed the inspected page")


def head_oid(entry):
    # QUEUED and UNMERGEABLE entries carry headCommit: null; they never match.
    return ((entry or {}).get("headCommit") or {}).get("oid")


matches = [entry for entry in entries if head_oid(entry) == head]
if len(matches) != 1:
    raise SystemExit("merge-group head did not match one queue entry")
by_head = {}
for entry in entries:
    if head_oid(entry):
        by_head.setdefault(head_oid(entry), []).append(entry)
group_entries = []
current = matches[0]
seen = set()
while True:
    oid = head_oid(current)
    if oid in seen:
        raise SystemExit("merge-group queue entry chain contains a cycle")
    seen.add(oid)
    group_entries.append(current)
    base_oid = (current.get("baseCommit") or {}).get("oid")
    if base_oid == base:
        break
    predecessors = by_head.get(base_oid, [])
    if not base_oid or len(predecessors) != 1:
        raise SystemExit("merge-group queue entries do not resolve back to its base SHA")
    current = predecessors[0]

ci_full = False
full_ci = False
numbers = []
for entry in group_entries:
    pull = entry.get("pullRequest") or {}
    head_repo = (pull.get("headRepository") or {}).get("nameWithOwner")
    label_data = pull.get("labels") or {}
    labels = label_data.get("nodes") or []
    if not head_repo or not pull.get("number") or label_data.get("pageInfo", {}).get("hasNextPage"):
        raise SystemExit("queued PR identity or complete labels are unavailable")
    numbers.append(pull["number"])
    ci_full = ci_full or any(label.get("name") == "ci:full" for label in labels)
    full_ci = full_ci or head_repo == repo

full_ci = full_ci or ci_full
group_pr_numbers = ",".join(map(str, reversed(numbers)))
print(f"{str(ci_full).lower()}\t{str(full_ci).lower()}\t{group_pr_numbers}")
' "$head" "$REPO" "$base" <<< "$queue")"; then
      emit all "" "" "merge-group PR identity could not be resolved; running full suite" "$base" true
    fi
    IFS=$'\t' read -r group_ci_full group_full_ci pr_number <<< "$decision"
    # Guardrails run on every in-scope merge group. PR CI runs them only for
    # internal PRs, so an in-scope fork-only group used to merge without them: fork #28091 broke
    # test_real_clock_budget_ratchet on main and 16 merge groups failed on it
    # before #29087 repaired main (2026-12-19, SCA-9202).
    group_full_ci=true
    if [ "$group_ci_full" = true ]; then
      emit all "" "" "ci:full label in queued PR group #$pr_number" "$base" true
    fi
    # Fast lane: a group that edits no shell script, dependency lock or CI
    # definition (Python included, via the selector's import graph) gets the
    # changed-path selection a pull request gets, diffed from where the queue
    # left the base branch, so every entry the commit merges is covered. The
    # selector keeps its own full-suite fallback for unmapped backend paths.
    # Guardrails are unchanged. Kill switch: repository variable
    # BACKEND_UNIT_MERGE_GROUP_FAST_LANE=off.
    diff_base="${MERGE_GROUP_DIFF_BASE:-}"
    if is_off "${MERGE_GROUP_FAST_LANE:-}"; then
      lane="BACKEND_UNIT_MERGE_GROUP_FAST_LANE kill switch is off"
    elif ! [[ "$diff_base" =~ ^[0-9a-f]{40}$ ]]; then
      lane="merge-group diff base is unavailable"
    elif lane="$(python3 "$(dirname "${BASH_SOURCE[0]}")/merge_group_fast_lane.py" "${MERGE_GROUP_CHANGED_FILES:-}")"; then
      emit merge_group "" "" "queued PR group #$pr_number: $lane" "$diff_base" "$group_full_ci"
    fi
    emit all "" "" "queued PR group #$pr_number is in backend unit scope (${lane:-fast lane check failed})" "$base" "$group_full_ci"
    ;;
  pull_request)
    # A re-run keeps the original event payload, so read the current labels:
    # "add ci:full, then Re-run all jobs" forces the full unit suite. A
    # failed read keeps ordinary PR selection (the nightly still runs all).
    if labels="$(gh api --method GET "repos/$REPO/issues/$PR_NUMBER/labels" --jq '.[].name' 2>/dev/null)"; then
      if grep -Fxq 'ci:full' <<<"$labels"; then
        emit all "" "" "ci:full label"
      fi
    else
      echo "::warning::Could not read PR labels; ci:full is not applied to backend unit selection."
    fi
    # UNIT_MODE reaches both the planner and the shard selector.
    emit pr "" "" "pull request changed files (graph hops: ${BACKEND_PR_SELECTION_HOPS:-2})"
    ;;
  push)
    if [ "${REF:-}" != refs/heads/main ]; then
      emit all "" "" "push to ${REF:-unknown ref}"
    fi
    if is_off "${MAIN_SELECTION:-}"; then
      emit all "" "" "BACKEND_UNIT_MAIN_SELECTION kill switch is off"
    fi
    lookup=""
    if ! lookup="$(gh api --method GET \
      "repos/$REPO/actions/workflows/$WORKFLOW_FILE/runs?branch=main&event=push&status=success&per_page=1" \
      --jq '"\(.total_count) \(.workflow_runs[0].head_sha // "")"' 2>/dev/null)"; then
      emit all "" "" "last successful main run lookup failed"
    fi
    green_count="${lookup%% *}"
    base="${lookup#* }"
    if ! [[ "$base" =~ ^[0-9a-f]{40}$ ]]; then
      emit all "" "" "no successful main push run to diff from"
    fi
    if ! [[ "$green_count" =~ ^[0-9]+$ ]]; then
      emit all "" "" "green main run count unavailable for rotation"
    fi
    # Keyed by the number of green main push runs, not run_number (which PR
    # runs also consume): consecutive green main runs walk slices 0..N-1, and
    # a red run repeats its slice on the next push.
    emit main "$base" "$((green_count % ROTATION_SLICES))/$ROTATION_SLICES" "changed since last green main run"
    ;;
  *)
    emit all "" "" "event ${EVENT_NAME:-unknown}"
    ;;
esac
