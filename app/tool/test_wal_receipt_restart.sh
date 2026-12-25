#!/usr/bin/env bash
# Preserve the real WAL index, preferences and fixture admission between fresh Flutter processes.
set -euo pipefail
cd "$(dirname "$0")/.."
WAL_RECEIPT_TEST_DIRECTORY="$(mktemp -d)"
export WAL_RECEIPT_TEST_DIRECTORY
trap 'rm -rf "$WAL_RECEIPT_TEST_DIRECTORY"' EXIT
flutter test --no-pub test/support/wals/receipt_restart_phase.dart
test -s "$WAL_RECEIPT_TEST_DIRECTORY/admitted.json"
flutter test --no-pub test/support/wals/receipt_restart_phase.dart
