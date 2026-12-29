#!/usr/bin/env bash
# Run the plugins credential-store suite against pinned dependencies plus
# fakeredis[lua], so the real Redis mirror Lua script runs (SCA-8460).
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root/plugins"
if ! command -v uv >/dev/null 2>&1; then
  echo 'Credential-store verification requires uv to install the pinned plugin dependencies.' >&2
  exit 1
fi
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
exec uv run --no-project --python "$python_version" --with-requirements requirements.txt \
  --with 'fakeredis[lua]==2.26.2' -- python -m unittest -v test_db_credential_store oauth.test_notion_crm_delivery
