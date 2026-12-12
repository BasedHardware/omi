#!/bin/bash
# Run from any directory. --pkg narrows only the live suite, never the CI mirror.
set -euo pipefail
cd "$(dirname "$0")/.."

usage() {
    echo "Usage: $0 [--fast] [--base REF] [--pkg ./package]..."
    echo "  --fast skips both race suites. Repeat --pkg for multiple live packages."
}

base=origin/main
fast=false
packages=()
while (($#)); do
    case "$1" in
        --fast) fast=true ;;
        --base|--pkg)
            if [[ -z ${2:-} || $2 == -* ]]; then usage >&2; exit 2; fi
            if [[ $1 == --base ]]; then base=$2; else packages+=("$2"); fi
            shift ;;
        -h|--help) usage; exit ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

production_deps() {
    local bins bin deps failed=0
    # Load the graph once. Each main package has its own transitive Deps list.
    bins=$(go list -deps -f '{{if and (not .DepOnly) (eq .Name "main")}}{{.ImportPath}} {{join .Deps " "}}{{end}}' ./cmd/...) || return 1
    [[ -n $bins ]] || { echo "No commands found" >&2; return 1; }
    while read -r bin deps; do
        [[ " $deps " == *" testing "* ]] || continue
        # Shrink only: queue.GuardedForTest imports testing until #28180.
        case "${bin#github.com/BasedHardware/omi/backend-go/cmd/}" in
            batchreplayd|batchshadowd|jobd|maintd|workerd)
                if [[ " $deps " == *" github.com/BasedHardware/omi/backend-go/internal/queue "* ]]; then
                    echo "Known queue dependency: $bin"
                    continue
                fi ;;
        esac
        echo "$bin depends on testing" >&2
        failed=1
    done <<<"$bins"
    return "$failed"
}

static_checks() {
    make arch && golangci-lint run ./...
}

docker_context() {
    python3 -B -m unittest discover -s scripts -p test_dockerignore.py &&
        python3 scripts/check-dockerignore.py
}

ci_race() {
    REDIS_TEST_ADDR="" TEST_REDIS_REQUIRED="" ./scripts/with-firestore.sh go test -race -count=1 ./...
}

live_race() (
    export TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1
    if ((${#packages[@]})); then
        ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh \
            go test -race -count=1 "${packages[@]}"
    else
        make check
    fi
)

scope() (
    local fork changed
    local paths=(.github/ ':(glob,icase)**/migrations/**/*.sql')
    cd .. || return 1
    fork=$(git merge-base "$base" HEAD) || return 1
    # Include commits even when an unstaged edit undoes them, and catch renames out.
    changed=$(
        git diff --no-renames --name-only "$fork" HEAD -- "${paths[@]}" &&
        git diff --no-renames --name-only --cached HEAD -- "${paths[@]}" &&
        git diff --no-renames --name-only -- "${paths[@]}" &&
        git ls-files --others --exclude-standard -- "${paths[@]}"
    ) || return 1
    if [[ -n $changed ]]; then
        printf 'Unexpected .github or migration changes since %s:\n%s\n' "$base" "$changed" >&2
        return 1
    fi
)

failed=0
results=()
gate() {
    local label=$1 status
    shift
    printf '\n== %s ==\n' "$label"
    if $fast && [[ $1 == *_race ]]; then
        status=SKIP
    elif "$@"; then
        status=PASS
    else
        status=FAIL
        failed=1
    fi
    results+=("$label" "$status")
}

gate "1  Vet all packages" make vet
gate "2  Production dependencies" production_deps
gate "3  Architecture and lint" static_checks
gate "4  Docker COPY sources" docker_context
gate "5  Race without Redis" ci_race
gate "6  Live race" live_race
gate "7  Scope" scope

printf '\n%-30s %s\n' Gate Result
printf '%-30s %s\n' "${results[@]}"
exit "$failed"
