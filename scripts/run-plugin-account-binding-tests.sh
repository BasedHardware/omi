#!/usr/bin/env bash
# Drive the standalone plugins' real FastAPI routes against the backend's real
# plugin-transport signer (plugins/test_omi_plugin_auth.py).
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
cd "$repo_root/plugins"
if ! command -v uv >/dev/null 2>&1; then
  echo 'Plugin account-binding verification requires uv to install the pinned test dependencies.' >&2
  exit 1
fi
uv run --no-project --python "$python_version" \
  --with 'fastapi==0.111.1' --with 'httpx==0.27.2' --with 'Jinja2==3.1.6' --with 'python-multipart==0.0.31' \
  --with 'PyJWT==2.15.1' --with 'cryptography==50.0.2' --with 'redis==5.0.8' --with 'pytest==8.4.1' \
  -- python -m pytest test_omi_plugin_auth.py -q -p no:cacheprovider -W ignore::DeprecationWarning "$@"
