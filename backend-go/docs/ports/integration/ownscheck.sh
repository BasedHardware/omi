#!/bin/bash
# ownscheck.sh <lane> [<head>] [<base>]: may this lane's branch be merged?
#
# Refuses (exit 1) when
#   - the branch's history was rewritten: the head recorded in seen.tsv is not an ancestor of
#     <head>; or
#   - merging the branch into <base> would change a path outside the lane's Owns in
#     lanes.tsv; or
#   - the branch does not merge into <base> without a conflict.
# <head> defaults to origin/lane/<lane>, <base> to HEAD. Exit 2 is a usage or lookup error.
#
# What is measured is the merge, not the branch's distance from a merge base: the trial merge
# of <head> into <base> (git merge-tree, which writes no ref and touches no file) against
# <base>. A lane that has merged the integration branch or origin/main carries their commits,
# and once two branches have merged each other there is more than one merge base, so a diff
# from "the" merge base lists the integration lane's own files as the lane's changes. The
# trial merge lists exactly what the lane would bring. Run it after <base> has merged
# origin/main (round.sh begin), or a lane that is ahead of <base> on main shows main's changes.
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
git merge-base "$base" "$head_sha" >/dev/null || { echo "ownscheck: $head shares no history with $base" >&2; exit 2; }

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

# The first line of merge-tree's output is the merged tree; after a conflict the conflicted
# paths follow it, up to a blank line.
if trial=$(git merge-tree --write-tree --name-only "$base" "$head_sha"); then
    conflicted=""
else
    conflicted=$(printf '%s\n' "$trial" | sed -n '2,/^$/p' | sed '/^$/d')
fi
tree=${trial%%$'\n'*}
git rev-parse --verify --quiet "$tree^{tree}" >/dev/null || { echo "ownscheck: the trial merge of $head_sha into $base wrote no tree" >&2; exit 2; }
while IFS= read -r path; do
    [[ -n $path ]] || continue
    echo "REFUSED $lane: conflicts with $base: $path"
    status=1
done <<<"$conflicted"

changed=0
while IFS= read -r path; do
    changed=$((changed + 1))
    if ! owned "$path"; then
        echo "REFUSED $lane: outside its Owns: $path"
        status=1
    fi
done < <(git diff --name-only "$base" "$tree")

if ((status == 0)); then
    echo "OK $lane: merging $head_sha would change $changed path(s), all inside its Owns"
fi
exit "$status"
