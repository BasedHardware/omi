#!/usr/bin/env bash
# Run the Notion CRM delivery-auth suite against the pinned plugin dependencies.
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root/plugins"
if [[ -n "${NOTION_CRM_TEST_PYTHON:-}" ]]; then
  exec "$NOTION_CRM_TEST_PYTHON" oauth/test_notion_crm_delivery_auth.py
fi
if ! command -v uv >/dev/null 2>&1; then
  echo 'Notion CRM verification requires uv to install the pinned plugin dependencies.' >&2
  exit 1
fi
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
exec uv run --no-project --python "$python_version" \
  --with 'fastapi==0.121.0' --with 'httpx==0.28.1' --with 'PyJWT==2.15.1' \
  --with 'cryptography==50.0.2' --with 'redis==5.0.8' --with 'requests==2.34.2' \
  --with 'Jinja2==3.1.6' --with 'pydantic==2.13.4' --with 'python-multipart==0.0.31' \
  -- python oauth/test_notion_crm_delivery_auth.py
