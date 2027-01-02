#!/usr/bin/env bash
# Run the structured-string-sink registry self-tests with the repository's locked
# PyYAML dependency, for the same reason as the checker wrapper beside it.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=dev-harness/_resolve_python.sh
source "$ROOT_DIR/scripts/dev-harness/_resolve_python.sh"

if ! BACKEND_PYTHON="$(dev_harness_canonical_python)" \
  || ! "$BACKEND_PYTHON" -c "import yaml" >/dev/null 2>&1; then
  VENV_PATH=.venv "$ROOT_DIR/backend/scripts/sync-python-deps.sh" --cheap-gate
  if ! BACKEND_PYTHON="$(dev_harness_canonical_python)"; then
    echo "FAIL: dependency sync did not create the canonical backend/.venv interpreter." >&2
    exit 1
  fi
fi

exec "$BACKEND_PYTHON" "$ROOT_DIR/.github/scripts/test_check_structured_string_sinks.py" "$@"
