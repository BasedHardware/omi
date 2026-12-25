#!/usr/bin/env bash
# Run the Notion CRM setup suite against the plugins service's pinned dependencies.
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root/plugins"
if ! command -v uv >/dev/null 2>&1; then
  echo 'Notion setup verification requires uv to install the pinned plugin dependencies.' >&2
  exit 1
fi
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
exec uv run --no-project --python "$python_version" --with-requirements requirements.txt \
  -- python oauth/test_notion_setup_auth.py
