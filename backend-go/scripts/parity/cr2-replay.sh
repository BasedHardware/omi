#!/bin/bash
# From backend-go, under omi-heavy. Restrict both stores to disposable local instances.
set -euo pipefail
unset TEST_DATABASE_URL FIRESTORE_EMULATOR_HOST
export TEST_FIRESTORE_REQUIRED=1
exec ./scripts/with-postgres.sh ./scripts/with-firestore.sh bash -ec '
    go test -count=1 -v -run "^TestCustodyMatchedReplay$" ./cmd/pushd
    go test -count=1 -v -run "^(TestExternalHandbackReadBudget|TestFinalHandbackInterruptedProjection|TestPythonEquivalent)$" ./internal/adapters/sessionstore -args -cr2-python="$PWD/../backend/.venv/bin/python"
'
