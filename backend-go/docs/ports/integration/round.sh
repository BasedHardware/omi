#!/bin/bash
# round.sh: the mechanical steps of a merge round (DESIGN.md, "Merge procedure").
#
#   round.sh begin          clean tree, fetch, integration branch is an ancestor, merge
#                           origin/main, only swarm paths differ from origin/main
#   round.sh lane <lane>    check and merge one lane branch; prints one verdict line:
#                           MERGED, UNCHANGED, ABSENT or REFUSED <why>
#   round.sh finish         record every lane's head in seen.tsv, rewrite ../README.md and
#                           rebuild ../../port-map.yaml from the units' sources.yaml
#
# Run it from the captain's worktree, lanes in lanes.tsv order. It never pushes, never forces
# and never edits a lane's files. A lane is merged without committing first; the mount list is
# regenerated into the same merge; build, archcheck and the lane's own quick tests run on that
# state; only then is the merge committed. Any failure aborts the merge, so a refused lane
# leaves no commit to revert. `make check` (through omi-heavy) is run once by hand after the
# last lane; the round file records its outcome.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
go_dir=$repo/backend-go
cd "$repo"

lanes() { awk -F'\t' '!/^#/ && NF >= 3 { print $1 }' "$here/lanes.tsv"; }
field() { awk -F'\t' -v lane="$1" -v n="$2" '$1 == lane { print $n }' "$here/lanes.tsv"; }

# owned_in OWNS PATH: is PATH inside one lane's Owns? The longest entry that is PATH or a
# directory above it decides; an entry that starts with ! excludes (as in ownscheck.sh).
owned_in() {
    local owns=$1 path=$2 entry prefix best="" verdict=1
    for entry in $owns; do
        prefix=${entry#!}
        if [[ $path == "$prefix" || $path == "$prefix"/* ]] && ((${#prefix} > ${#best})); then
            best=$prefix
            if [[ $entry == !* ]]; then verdict=1; else verdict=0; fi
        fi
    done
    return "$verdict"
}

# swarm_path PATH: is PATH inside some lane's Owns?
swarm_path() {
    local owns
    while IFS= read -r owns; do
        if owned_in "$owns" "$1"; then
            return 0
        fi
    done < <(awk -F'\t' '!/^#/ && NF >= 3 { print $3 }' "$here/lanes.tsv")
    return 1
}

begin() {
    if [[ -n $(git status --porcelain) ]]; then
        echo "REFUSED: the worktree is not clean (git status); finish or abort what is there first" >&2
        exit 1
    fi
    if git rev-parse --verify --quiet MERGE_HEAD >/dev/null; then
        echo "REFUSED: a merge is in progress; git merge --abort, then begin again" >&2
        exit 1
    fi
    git fetch --quiet origin main go-port/integration
    if ! git merge-base --is-ancestor origin/go-port/integration HEAD; then
        echo "REFUSED: origin/go-port/integration has commits this branch does not: someone else wrote it." >&2
        echo "  Inspect them (git log HEAD..origin/go-port/integration), merge them here, re-check; never force." >&2
        exit 1
    fi
    # No leading +: Git itself rejects a rewritten lane branch. Other worktrees share these
    # tracking refs and may have force-updated them already, so seen.tsv is the record that
    # counts; this is the second line.
    if ! git fetch --quiet origin 'refs/heads/lane/gp-*:refs/remotes/origin/lane/gp-*' \
        'refs/heads/lane/wave0-cloud-harness:refs/remotes/origin/lane/wave0-cloud-harness'; then
        echo "NOTE: the lane fetch rejected at least one ref (a rewritten branch); ownscheck will name it"
    fi
    git merge --no-edit origin/main
    local stray=0 path
    while IFS= read -r path; do
        if ! swarm_path "$path"; then
            echo "REFUSED: differs from origin/main outside every lane's Owns: $path" >&2
            stray=1
        fi
    done < <(git diff --name-only origin/main HEAD)
    ((stray == 0)) || exit 1
    echo "BEGUN at $(git rev-parse HEAD) (origin/main $(git rev-parse origin/main))"
}

# go_packages LANE: the lane's owned Go directories that exist, as ./dir/... patterns.
go_packages() {
    local entry dir
    for entry in $(field "$1" 3); do
        [[ $entry == !* || $entry != backend-go/* ]] && continue
        dir=${entry#backend-go/}
        if [[ -d $go_dir/$dir ]] && find "$go_dir/$dir" -name '*.go' -print -quit | grep -q .; then
            echo "./$dir/..."
        elif [[ -f $go_dir/$dir && $dir == *.go ]]; then
            echo "./$(dirname "$dir")"
        fi
    done | sort -u
}

refuse() {
    git merge --abort 2>/dev/null || true
    echo "REFUSED $1: $2"
    exit 1
}

lane() {
    local name=$1 head log
    [[ -n $(field "$name" 1) ]] || { echo "round: lane $name is not in lanes.tsv" >&2; exit 2; }
    if ! head=$(git rev-parse --verify --quiet "origin/lane/$name^{commit}"); then
        echo "ABSENT $name: no origin/lane/$name"
        return 0
    fi
    if git merge-base --is-ancestor "$head" HEAD; then
        echo "UNCHANGED $name: $head is already merged"
        return 0
    fi
    "$here/ownscheck.sh" "$name" "$head" HEAD || { echo "REFUSED $name: ownership (above)"; exit 1; }
    log=$(mktemp "${TMPDIR:-/tmp}/round-$name.XXXXXX")
    if ! git merge --no-ff --no-commit "$head" >"$log" 2>&1; then
        tail -n 5 "$log"
        refuse "$name" "merge conflict with the integration branch (the lane merges origin/go-port/integration and resolves inside its own files)"
    fi
    (cd "$go_dir" && go run ./tools/mountgen ./cmd/apid) >"$log" 2>&1 || { cat "$log"; refuse "$name" "mountgen refused its mount file"; }
    git add "$go_dir/cmd/apid/units_gen.go"
    (cd "$go_dir" && go build ./...) >"$log" 2>&1 || { tail -n 30 "$log"; refuse "$name" "go build ./... fails with it merged"; }
    (cd "$go_dir" && go run ./tools/archcheck .) >"$log" 2>&1 || { tail -n 40 "$log"; refuse "$name" "make arch fails with it merged"; }
    local packages=()
    read -r -a packages <<<"$(go_packages "$name" | tr '\n' ' ')"
    if ((${#packages[@]} > 0)); then
        (cd "$go_dir" && go vet "${packages[@]}" && go test -count=1 "${packages[@]}" ./cmd/apid) >"$log" 2>&1 ||
            { tail -n 40 "$log"; refuse "$name" "its package tests fail (quick run, no emulators)"; }
    fi
    git commit --quiet --no-edit -m "merge(go-port): lane/$name at ${head:0:11}

Ownership checked by ownscheck.sh; mount list regenerated; go build, archcheck and the
lane's quick tests pass on the merged tree.

Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>"
    rm -f "$log"
    echo "MERGED $name at $head"
}

finish() {
    local name head unit apid_unit merged routes cases departures base requests answered open tmp merges
    routes=$(cd "$go_dir" && go run ./cmd/apid -print-routes)
    merges=$(git log --first-parent --format=%s --grep='^merge(go-port): lane/' HEAD)
    tmp=$(mktemp "${TMPDIR:-/tmp}/round-seen.XXXXXX")
    grep '^#' "$here/seen.tsv" >"$tmp"
    {
        cat "$here/README.head.md"
        echo
        echo "| Lane | Unit | Seen head | Merged head | Routes mounted | Case files | Accepted departures | Open requests |"
        echo "| --- | --- | --- | --- | --- | --- | --- | --- |"
        for name in $(lanes); do
            unit=$(field "$name" 2)
            apid_unit=$unit
            case $unit in
            developer-api) apid_unit=developer ;;
            conversations-read) apid_unit=conversations ;;
            esac
            head=$(git rev-parse --verify --quiet "origin/lane/$name^{commit}" || true)
            merged="not merged"
            if [[ -n $head ]]; then
                printf '%s\t%s\n' "$name" "$head" >>"$tmp"
                if git merge-base --is-ancestor "$head" HEAD; then
                    base=$head
                else
                    base=$(awk -v prefix="merge(go-port): lane/$name at " 'index($0, prefix) == 1 { print $4; exit }' <<<"$merges")
                fi
                if [[ -n $base ]]; then
                    merged="\`${base:0:11}\`"
                fi
                if [[ $name == gp-00-captain ]]; then
                    merged="(this branch)"
                fi
            fi
            cases=$( (find "$go_dir/parity/corpus/$unit" -name '*.json' ! -name MANIFEST.json ! -name openapi.json 2>/dev/null || true) | wc -l | tr -d ' ')
            departures=$( (grep -l '"expect_go": *[^n ]' "$go_dir/parity/corpus/$unit"/*.json 2>/dev/null || true) | wc -l | tr -d ' ')
            open=""
            for requests in "$go_dir/docs/ports/$unit/requests"/*.md; do
                [[ -e $requests ]] || continue
                answered=$here/answers/$unit-$(basename "$requests")
                # An answer that says "Status: open" has not closed its request.
                if [[ ! -e $answered ]] || grep -q '^Status: open' "$answered"; then
                    open+="\`$(basename "$requests" .md)\` "
                fi
            done
            printf '| %s | %s | %s | %s | %s | %s | %s | %s |\n' "$name" "$unit" \
                "${head:+\`${head:0:11}\`}" "$merged" \
                "$(printf '%s\n' "$routes" | awk -F'\t' -v unit="$apid_unit" '$3 == unit' | wc -l | tr -d ' ')" \
                "$cases" "$departures" "${open:-none}"
        done
    } >"$here/../README.md"
    mv "$tmp" "$here/seen.tsv"
    port_map
    echo "FINISHED: seen.tsv and docs/ports/README.md rewritten; review, run make check through omi-heavy, write rounds/<UTC>.md, commit, push"
}

# port_map rebuilds docs/port-map.yaml: the file as it is on origin/main (the finalization and
# batch families, byte for byte), then each unit's own list from docs/ports/<unit>/sources.yaml
# under the unit's name, in lanes.tsv order.
#
# Lanes wrote sources.yaml in several layouts, and all are read. A list item counts when it is
# a path (`- backend/x.py`) or a mapping that starts with one (`- python: backend/x.py`), and
# the nearest key above it that has no value of its own is `sources`, the unit's name or
# `ported`, or there is no such key (a bare top-level list). Lists under any other key
# (`shared`, `inventory`, `depends_on`) are what the unit reads, not what it replaces, and are
# left out. Only exact backend/**/*.py paths are taken, each once; any other counted item is
# named on stderr and left out, and a unit with no path gets no family, because the
# port-drift hook refuses an empty one.
port_map() {
    local name unit sources paths
    {
        git show origin/main:backend-go/docs/port-map.yaml
        for name in $(lanes); do
            unit=$(field "$name" 2)
            sources=$go_dir/docs/ports/$unit/sources.yaml
            [[ -f $sources ]] || continue
            paths=$(awk -v unit="$unit" '
                /^[ \t]*[A-Za-z_][A-Za-z0-9_-]*:[ \t]*(#.*)?$/ { key = $1; sub(/:.*/, "", key); next }
                /^[ \t]*- / && (key == "" || key == "sources" || key == unit || key == "ported") {
                    item = $0
                    sub(/[ \t]*#.*$/, "", item)
                    sub(/^[ \t]*- (python:[ \t]*)?/, "", item)
                    gsub(/["\047 \t]/, "", item)
                    if (item ~ /^backend\/([A-Za-z0-9_-]+\/)*[A-Za-z0-9_-]+\.py$/) {
                        if (!(item in seen)) { seen[item] = 1; print "  - " item }
                    } else {
                        print "port map: " unit ": not an exact backend Python path, left out: " item > "/dev/stderr"
                    }
                }' "$sources")
            if [[ -z $paths ]]; then
                echo "port map: $unit: sources.yaml lists no path; no family written" >&2
                continue
            fi
            echo "$unit:"
            echo "$paths"
        done
    } >"$go_dir/docs/port-map.yaml.tmp"
    mv "$go_dir/docs/port-map.yaml.tmp" "$go_dir/docs/port-map.yaml"
}

case ${1:-} in
begin) begin ;;
lane) [[ $# -eq 2 ]] || { echo "usage: round.sh lane <lane>" >&2; exit 2; }; lane "$2" ;;
finish) finish ;;
*)
    echo "usage: round.sh begin | lane <lane> | finish" >&2
    exit 2
    ;;
esac
