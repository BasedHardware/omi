#!/bin/bash
# with-cloud.sh CMD...: run CMD the way a credential-free cloud sandbox must run it.
#
# As root with the system Postgres 16 that scripts/cloud-setup.sh configured, this starts the
# service and points TEST_DATABASE_URL at it: initdb and pg_ctl refuse to run as root, so
# with-postgres.sh cannot start its private server there. Otherwise TEST_DATABASE_URL is left
# alone and with-postgres.sh starts a private server.
#
# It always requires the Firestore emulator and Redis (nothing skips silently), and it
# refuses to continue when a credential variable is set or a *_HOST variable names a host
# that is not loopback: a parity run has nothing to reach production with.
set -euo pipefail

if [[ $# -eq 0 ]]; then
    echo "usage: with-cloud.sh CMD..." >&2
    exit 2
fi

for name in GOOGLE_APPLICATION_CREDENTIALS SERVICE_ACCOUNT_JSON; do
    if [[ -n ${!name:-} ]]; then
        echo "with-cloud.sh: $name is set; unset it: a parity run uses no credential" >&2
        exit 2
    fi
done

# loopback HOSTVALUE: true for an empty value, a unix socket, localhost, 127.0.0.0/8 or ::1,
# with an optional scheme, port and path.
loopback() {
    local value=$1
    [[ -z $value || $value == unix:* || $value == /* ]] && return 0
    value=${value#*://}
    value=${value%%/*}
    if [[ $value == \[*\]* ]]; then
        value=${value#\[}
        value=${value%%\]*}
    elif [[ $value != *:*:* ]]; then
        value=${value%%:*}
    fi
    [[ $value == localhost || $value == ::1 || $value =~ ^127\.[0-9]+\.[0-9]+\.[0-9]+$ ]]
}

while IFS= read -r name; do
    if ! loopback "${!name}"; then
        echo "with-cloud.sh: $name is not a loopback address; unset it: a parity run reaches loopback only" >&2
        exit 2
    fi
done < <(compgen -e | grep -E '_HOST$' || true)

if [[ $(id -u) -eq 0 && -z ${TEST_DATABASE_URL:-} && -x /usr/lib/postgresql/16/bin/pg_ctl ]]; then
    service postgresql start >/dev/null
    export TEST_DATABASE_URL="postgres://postgres:test@127.0.0.1:5432/postgres?sslmode=disable"
fi

# A temp directory behind a symlink (macOS: /var is /private/var) fails tests that compare
# a temp path with its resolved form. Hand every command the resolved directory.
if [[ -d ${TMPDIR:-} ]]; then
    TMPDIR=$(cd "$TMPDIR" && pwd -P)
    export TMPDIR
fi

export TEST_FIRESTORE_REQUIRED=1 TEST_REDIS_REQUIRED=1
exec "$@"
