#!/usr/bin/env bash
# Run the plugins Redis TLS suite against the pinned plugin dependencies, so the
# real redis-py connection classes complete loopback TLS handshakes.
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_root/plugins"
if ! command -v uv >/dev/null 2>&1; then
  echo 'Plugin Redis TLS verification requires uv to install the pinned plugin dependencies.' >&2
  exit 1
fi
python_version="$(tr -d '[:space:]' < "$repo_root/backend/.python-version")"
exec uv run --no-project --python "$python_version" --with-requirements requirements.txt \
  -- python -m unittest -v test_redis_tls
