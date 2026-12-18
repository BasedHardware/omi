#!/bin/bash
# Run CMD on a private Postgres 16 cluster with pg_stat_statements and one DB per side.
set -euo pipefail
if [[ $# -eq 0 ]]; then
    echo 'usage: with-metered-postgres.sh CMD [ARGS...]' >&2
    exit 2
fi

# Prevent libpq ambient service and host-address settings from overriding the socket.
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGPORT
pg_bin=
for candidate in "${PG_BIN:-}" /opt/homebrew/opt/postgresql@16/bin /usr/lib/postgresql/16/bin /usr/local/opt/postgresql@16/bin; do
    if [[ -x "$candidate/pg_ctl" ]] && [[ "$("$candidate/pg_ctl" --version)" == *" 16."* ]]; then
        pg_bin=$candidate
        break
    fi
done
if [[ -z $pg_bin ]]; then
    echo 'with-metered-postgres.sh requires Postgres 16 (set PG_BIN to its bin directory)' >&2
    exit 2
fi

# Keep the socket path short on macOS. mktemp gives the containing directory mode 0700.
cluster=$(mktemp -d /tmp/batch-meter.XXXXXXXX)
child=
cleanup() {
    status=$?
    trap - EXIT
    if [[ -n $child ]]; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    if [[ -f "$cluster/data/postmaster.pid" ]]; then
        if ! "$pg_bin/pg_ctl" -D "$cluster/data" -m immediate -w -t 10 stop >/dev/null 2>&1; then
            echo "with-metered-postgres.sh could not stop its private cluster at $cluster" >&2
            exit 1
        fi
    fi
    rm -rf -- "$cluster"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

auth_host=reject
listen=''
port=5432
if [[ ${BATCH_METER_LOOPBACK:-0} == 1 ]]; then
    auth_host=trust
    listen=127.0.0.1
    port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
    export TEST_DATABASE_URL="postgres://postgres@127.0.0.1:$port/postgres?sslmode=disable"
fi
"$pg_bin/initdb" -D "$cluster/data" -U postgres --auth-local=trust --auth-host="$auth_host"     --no-locale --encoding=UTF8 >"$cluster/init.log" 2>&1 || { cat "$cluster/init.log" >&2; exit 1; }
cat >>"$cluster/data/postgresql.conf" <<CONF
listen_addresses = '$listen'
port = $port
autovacuum = off
unix_socket_directories = '$cluster'
shared_preload_libraries = 'pg_stat_statements'
pg_stat_statements.track = 'top'
pg_stat_statements.track_utility = on
CONF
"$pg_bin/pg_ctl" -D "$cluster/data" -w -t 20 -l "$cluster/server.log" start >/dev/null || {
    cat "$cluster/server.log" >&2
    exit 1
}

export BATCH_METER_PSQL="$pg_bin/psql"
export BATCH_METER_SOCKET="$cluster"
export BATCH_METER_ADMIN_URL="postgresql://postgres@/postgres?host=$cluster&port=$port"
export BATCH_METER_PYTHON_FROZEN_URL="postgresql://postgres@/batch_python_frozen?host=$cluster"
export BATCH_METER_PYTHON_BASE_URL="postgresql://postgres@/batch_python_base?host=$cluster"
export BATCH_METER_GO_URL="postgresql://postgres@/batch_go?host=$cluster"

"$BATCH_METER_PSQL" -X -q -v ON_ERROR_STOP=1 --dbname "$BATCH_METER_ADMIN_URL" <<'SQL'
CREATE EXTENSION pg_stat_statements;
CREATE DATABASE batch_python_frozen;
CREATE DATABASE batch_python_base;
CREATE DATABASE batch_go;
SQL
"$@" <&0 &
child=$!
status=0
wait "$child" || status=$?
child=
exit "$status"
