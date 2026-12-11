#!/usr/bin/env bash
# Toolchain for backend-go and the Python recorder on a bare Ubuntu 24.04 x86_64 VM.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SUDO=""; [[ $(id -u) -eq 0 ]] || SUDO="sudo"
missing() { ! command -v "$1" >/dev/null 2>&1; }

pkgs=()
[[ -x /usr/lib/postgresql/16/bin/pg_ctl ]] || pkgs+=(postgresql-16)
missing redis-server && pkgs+=(redis-server)
missing java && pkgs+=(openjdk-21-jre-headless)
missing npm && pkgs+=(nodejs npm)
if ((${#pkgs[@]})); then $SUDO apt-get update -y && $SUDO apt-get install -y --no-install-recommends "${pkgs[@]}"; fi

missing firebase && $SUDO npm install -g firebase-tools@15
firebase setup:emulators:firestore || true          # caches the emulator jar

if missing go; then
  curl -fsSL https://go.dev/dl/go1.27.0.linux-amd64.tar.gz | $SUDO tar -C /usr/local -xz
  $SUDO ln -sf /usr/local/go/bin/go /usr/local/bin/go
fi

# A system Postgres for root sessions: initdb and pg_ctl refuse to run as root,
# so scripts/with-postgres.sh cannot start its private server there.
if [[ $(id -u) -eq 0 ]]; then
  printf 'max_connections=300\nfsync=off\n' > /etc/postgresql/16/main/conf.d/omi-test.conf
  service postgresql start
  runuser -u postgres -- psql -qc "ALTER USER postgres PASSWORD 'test'"
fi

root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
if [[ -f $root/backend-go/go.mod ]]; then
  (
    cd "$root/backend-go"
    go mod download                                   # any Go >= 1.21 fetches the toolchain go.mod names
    go build ./... && go vet ./... >/dev/null 2>&1 || true
    go run github.com/golangci/golangci-lint/v2/cmd/golangci-lint@v2.15.0 version || true
    go test -race -count=1 -run '^$' ./... >/dev/null 2>&1 || true   # compile test binaries, warm the cache
  ) &
fi
if [[ -f $root/backend/pylock.toml ]]; then
  (
    cd "$root/backend"
    missing uv && pip install --quiet uv
    uv venv --python "$(cat .python-version)" .venv
    uv pip sync pylock.toml --python .venv/bin/python
    .venv/bin/python scripts/prewarm_tiktoken_cache.py || true
  ) &
fi
wait
