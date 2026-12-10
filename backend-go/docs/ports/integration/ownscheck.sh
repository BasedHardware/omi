#!/bin/bash
# ownscheck.sh <lane> [<head>] [<base>]: may this lane's branch be merged?
#
# Refuses (exit 1) when
#   - the branch's history was rewritten: the head recorded in seen.tsv is not an ancestor of
#     <head>; or
#   - the branch changes a path outside the lane's Owns in lanes.tsv, measured from its merge
#     base with <base>.
# <head> defaults to origin/lane/<lane>, <base> to HEAD. Exit 2 is a usage or lookup error.
#
# It is the by-hand ownership check of the merge round (DESIGN.md, "Merge procedure"). Once the
# parity harness is merged, `go run ./tools/parity lanecheck` does the same from each unit's
# go_paths and also checks recorded cases; this script stays for lanes with no registry entry.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 3 ]]; then
    echo "usage: ownscheck.sh <lane> [<head>] [<base>]" >&2
    exit 2
fi
lane=$1
head=${2:-origin/lane/$lane}
base=${3:-HEAD}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

owns=$(awk -F'\t' -v lane="$lane" '$1 == lane { print $3 }' "$here/lanes.tsv")
if [[ -z $owns ]]; then
    echo "ownscheck: lane $lane is not in lanes.tsv" >&2
    exit 2
fi
head_sha=$(git rev-parse --verify --quiet "$head^{commit}") || { echo "ownscheck: no commit $head" >&2; exit 2; }
merge_base=$(git merge-base "$base" "$head_sha") || { echo "ownscheck: $head shares no history with $base" >&2; exit 2; }

status=0
seen=$(awk -F'\t' -v lane="$lane" '$1 == lane { print $2 }' "$here/seen.tsv")
if [[ -n $seen ]] && ! git merge-base --is-ancestor "$seen" "$head_sha"; then
    echo "REFUSED $lane: history rewritten: $seen (last seen) is not an ancestor of $head_sha"
    status=1
fi

# owned PATH: the longest entry that is PATH or a directory above it decides; an entry that
# starts with ! excludes.
owned() {
    local path=$1 entry prefix best="" verdict=1
    for entry in $owns; do
        prefix=${entry#!}
        if [[ $path == "$prefix" || $path == "$prefix"/* ]] && ((${#prefix} > ${#best})); then
            best=$prefix
            if [[ $entry == !* ]]; then verdict=1; else verdict=0; fi
        fi
    done
    return "$verdict"
}

changed=0
while IFS= read -r path; do
    changed=$((changed + 1))
    if ! owned "$path"; then
        echo "REFUSED $lane: outside its Owns: $path"
        status=1
    fi
done < <(git diff --name-only "$merge_base" "$head_sha")

if ((status == 0)); then
    echo "OK $lane: $changed changed path(s), all inside its Owns ($merge_base..$head_sha)"
fi
exit "$status"
