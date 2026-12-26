#!/usr/bin/env bash
# Write every path a merge-group commit adds to its base branch, NUL-separated.
#
# merge_group.base_sha is the previous queue entry, not the base branch. The
# queue groups with HEADGREEN: the last entry's required checks merge every
# entry ahead of it. A check scoped by base_sha..head_sha therefore skips for
# a docs-only last entry while a backend change ahead of it merges on that
# skip. Diffing from where the queue left the base branch covers every entry
# the commit would merge.
#
#   usage: merge_group_changed_files.sh OUTPUT_FILE
#   env:   MERGE_GROUP_BASE_REF, MERGE_GROUP_HEAD_SHA, GITHUB_OUTPUT (optional)
#
# Needs full commit history (fetch-depth 0). Any failure exits non-zero, so the
# required check fails rather than skipping on a diff it could not read.
set -euo pipefail

out="${1:?usage: merge_group_changed_files.sh OUTPUT_FILE}"
branch="${MERGE_GROUP_BASE_REF:-}"
branch="${branch#refs/heads/}"
head="${MERGE_GROUP_HEAD_SHA:-}"
if [[ -z "$branch" || ! "$head" =~ ^[0-9a-f]{40}$ ]]; then
  echo "::error::merge-group base ref and full head SHA are required"
  exit 1
fi
if [[ "$(git rev-parse HEAD)" != "$head" ]]; then
  echo "::error::checkout does not match the merge-group head SHA"
  exit 1
fi
# The job's fetch-depth 0 checkout (and its recovery) already fetched every
# branch head, so origin/$branch is the live base ref. Never re-fetch it here:
# a transient github.com outage turned that redundant fetch into a step
# timeout on a clean commit (run 50423874951 attempt 1).
group_base="$(git merge-base "refs/remotes/origin/$branch" "$head")"
"$(git rev-parse --show-toplevel)/scripts/changed-files" --null "$group_base" "$head" > "$out"
echo "Merge group $head left $branch at $group_base."
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  printf 'changed_files_file=%s\ngroup_base=%s\n' "$out" "$group_base" >> "$GITHUB_OUTPUT"
fi
