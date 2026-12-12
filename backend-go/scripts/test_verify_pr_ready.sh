#!/bin/bash
# Exercise the fast path without running the other gates or requiring a PATH linter.
set -euo pipefail
cd "$(dirname "$0")"

make() { echo "make $*"; }
go() { echo "example/cmd/app fmt"; }
git() { :; }
python3() { :; }
golangci-lint() { echo "unexpected PATH linter" >&2; return 1; }

export -f make go git python3 golangci-lint
output=$(bash ./verify-pr-ready.sh --fast) || { echo "$output"; exit 1; }
grep -Fxq 'make arch lint' <<<"$output" || { echo "$output"; exit 1; }
