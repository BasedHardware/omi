#!/bin/bash
# verify-pr-ready.sh [BASE]: what Backend Go Checks runs, as one command on a merged tree.
#
# An integrator runs this on a batch (several lanes merged onto an integration branch, or a
# bundle worktree) before opening the pull request that promotes it. It runs the two steps
# of the CI job in order: applied migrations are unchanged since BASE, then `make check`
# (vet, lint, structural rules and every test with the race detector). `go vet` alone is not
# a substitute: the first break on 2026-12-12 (SCA-8664) was a test that vet passes.
#
# BASE is the ref the batch will merge into (default origin/main). `make check` needs
# Postgres 16 and Redis; see the Makefile for how each test server is found or started.
set -euo pipefail

base=${1:-origin/main}
cd "$(dirname "$0")/.."
./scripts/migrations-frozen.sh "$(git merge-base "$base" HEAD)"
# Docker COPY/ADD sources must survive .dockerignore (the #28206 deploy-build break).
python3 scripts/check-dockerignore.py
exec make check
