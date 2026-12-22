#!/bin/bash
# retry-download.sh CMD...: run a fetch-only CMD, retrying a transient failure.
#
# The go command fetches each missing module once and has no retry of its own. This
# module pins golangci-lint as a `go run` tool, so the linter's own module graph
# (~250 modules, none of them in this module's go.sum) is fetched on the machine
# that first lints, inside the check. One transient proxy reset is enough to fail
# the whole check: Backend Go Checks run 48674672607 attempt 1 died on
#   read "https://proxy.golang.org/github.com/kunwardeep/paralleltest/@v/v1.0.16.zip":
#   stream error: stream ID 519; INTERNAL_ERROR; received from peer
# while attempt 2 of the same commit passed.
#
# Only pass a command whose whole job is fetching or building an input
# (go mod download, the pinned linter build). Never wrap a check: a retried check
# runs its work more than once and can hide a real finding behind a later pass.
# Finished downloads stay in GOMODCACHE, so the next attempt resumes the fetch
# instead of starting over.
#
# DOWNLOAD_ATTEMPTS (default 3) and DOWNLOAD_RETRY_DELAY_SECONDS (default 5) tune
# the bound; both are environment inputs so the contract test can drive them.
set -euo pipefail

attempts=${DOWNLOAD_ATTEMPTS:-3}
delay=${DOWNLOAD_RETRY_DELAY_SECONDS:-5}

if [[ $# -eq 0 ]]; then
    echo "retry-download.sh: no command to run" >&2
    exit 2
fi

attempt=1
while true; do
    status=0
    "$@" || status=$?
    if (( status == 0 )); then
        exit 0
    fi
    if (( attempt >= attempts )); then
        echo "retry-download.sh: $* failed ${attempts} attempt(s); last exit ${status}" >&2
        exit "$status"
    fi
    echo "retry-download.sh: attempt ${attempt}/${attempts} of $* exited ${status}; retrying in ${delay}s" >&2
    sleep "$delay"
    attempt=$((attempt + 1))
done
