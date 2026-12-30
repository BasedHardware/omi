#!/usr/bin/env bash
# Run the Zapier suite against pinned dependencies or a supplied local Python.
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root/plugins"
if [[ -n "${ZAPIER_TEST_PYTHON:-}" ]]; then
  exec "$ZAPIER_TEST_PYTHON" zapier/test_zapier_hardening.py
fi
if ! command -v uv >/dev/null 2>&1; then
  echo 'Zapier verification requires uv to install the pinned plugin dependencies.' >&2
  exit 1
fi
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
exec uv run --no-project --python "$python_version" --with-requirements requirements.txt \
  -- python zapier/test_zapier_hardening.py
