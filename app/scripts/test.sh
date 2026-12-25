#!/usr/bin/env bash
# Omi App — Test Runner: unit + widget tests.
# Usage:
#   bash app/scripts/test.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "🧪 Running unit & widget tests..."
cd "$APP_DIR"
bash scripts/validate_mobile_build_config_test.sh
bash scripts/mobile_build_wrapper_test.sh
bash scripts/build_provenance_dart_defines_test.sh
bash test/shell/l10n_tool_test.sh
flutter test
