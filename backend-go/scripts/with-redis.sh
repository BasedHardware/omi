#!/bin/bash
# with-redis.sh CMD...: run CMD with REDIS_TEST_ADDR pointing at a private Redis server.
#
# If REDIS_TEST_ADDR is already set, CMD runs against it. Otherwise this starts redis-server
# on a free loopback port with persistence off, runs CMD, and stops the server on any exit.
# Tests use their own random keys, so one server serves a whole run.
#
# Without redis-server, CMD still runs and the Redis tests skip with a notice, unless
# TEST_REDIS_REQUIRED=1: few packages touch Redis, so a missing server must not block
# unrelated work.
set -euo pipefail

if [[ -n ${REDIS_TEST_ADDR:-} ]]; then
    export TEST_REDIS_REQUIRED=1
    exec "$@"
fi
if ! command -v redis-server >/dev/null 2>&1; then
    if [[ ${TEST_REDIS_REQUIRED:-} == 1 ]]; then
        echo "with-redis.sh: redis-server is required (TEST_REDIS_REQUIRED=1)" >&2
        exit 2
    fi
    cat >&2 <<'MSG'
with-redis.sh: NOTICE: no redis-server on PATH.
  Tests that read or write Redis will SKIP in this run.
  If you changed internal/platform/redisx or an adapter that uses it, install Redis 7
  (brew install redis, apt-get install redis-server) and run this again before pushing.
MSG
    exec "$@"
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/backend-go-redis.XXXXXXXX")
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
redis-server --bind 127.0.0.1 --port "$port" --save '' --appendonly no --dir "$work" \
    --requirepass backend-go-test --daemonize no --loglevel warning >"$work/redis.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -rf -- "$work"' EXIT
for _ in $(seq 1 100); do
    if redis-cli -h 127.0.0.1 -p "$port" -a backend-go-test --no-auth-warning ping >/dev/null 2>&1; then
        break
    fi
    sleep 0.05
done
redis-cli -h 127.0.0.1 -p "$port" -a backend-go-test --no-auth-warning ping >/dev/null
export REDIS_TEST_ADDR="127.0.0.1:$port" REDIS_TEST_PASSWORD=backend-go-test TEST_REDIS_REQUIRED=1
"$@"
