#!/bin/bash
# cloud-doctor.sh: is this machine worth driving? Read-only: it starts nothing and writes
# nothing. Prints each tool the parity loop needs with its version, whether each service can
# be reached or started, then the harness half (digest, units, scope) from tools/parity.
# Exits 1 when something the loop requires is missing.
set -uo pipefail

cd "$(dirname "$0")/.."
bad=0
row() { printf '%-9s %s\n' "$1" "$2"; }
need() {
    local name=$1 version
    shift
    if version=$("$@" 2>&1 | head -n 1) && [[ -n $version ]]; then
        row "$name" "$version"
    else
        row "$name" "MISSING"
        bad=1
    fi
}

row machine "$(uname -sm), $(getconf _NPROCESSORS_ONLN) cores, uid $(id -u)"
need go go version
need java java -version
need node node --version
need firebase firebase --version

jar=$(ls "${HOME}"/.cache/firebase/emulators/cloud-firestore-emulator-*.jar 2>/dev/null | head -n 1)
if [[ -n $jar ]]; then row emulator "cached $(basename "$jar")"; else
    row emulator "jar not cached: firebase setup:emulators:firestore (needs the package registry)"
    bad=1
fi
if [[ -n ${FIRESTORE_EMULATOR_HOST:-} ]]; then
    if (exec 3<>"/dev/tcp/${FIRESTORE_EMULATOR_HOST%:*}/${FIRESTORE_EMULATOR_HOST##*:}") 2>/dev/null; then
        row firestore "reachable at $FIRESTORE_EMULATOR_HOST"
    else
        row firestore "FIRESTORE_EMULATOR_HOST=$FIRESTORE_EMULATOR_HOST does not answer"
        bad=1
    fi
else
    row firestore "not running; with-firestore.sh starts a private emulator per run"
fi

pg=
for dir in "${PG_BIN:-}" "$(dirname "$(command -v pg_ctl 2>/dev/null || true)")" \
    /opt/homebrew/opt/postgresql@16/bin /usr/lib/postgresql/16/bin /usr/local/opt/postgresql@16/bin; do
    if [[ -n $dir && -x $dir/pg_ctl && -x $dir/initdb ]]; then pg=$dir; break; fi
done
if [[ -z $pg ]]; then
    row postgres "MISSING (Postgres 16)"
    bad=1
elif [[ $(id -u) -eq 0 ]]; then
    if (exec 3<>/dev/tcp/127.0.0.1/5432) 2>/dev/null; then
        row postgres "$("$pg/pg_ctl" --version), system service answers on 127.0.0.1:5432"
    else
        row postgres "$("$pg/pg_ctl" --version), system service not running; with-cloud.sh starts it"
    fi
else
    row postgres "$("$pg/pg_ctl" --version), private server per run (with-postgres.sh)"
fi
need redis redis-server --version

py=../backend/.venv/bin/python
if [[ -x $py ]]; then
    row python "$("$py" --version 2>&1) in backend/.venv (the recorder: make parity-record)"
else
    row python "no backend/.venv: recording is unavailable here, replaying is not affected"
fi

for name in GOOGLE_APPLICATION_CREDENTIALS SERVICE_ACCOUNT_JSON; do
    if [[ -n ${!name:-} ]]; then
        row secrets "$name is set: unset it"
        bad=1
    fi
done
[[ $bad -eq 0 ]] && row secrets "no credential variable set"

go run ./tools/parity doctor || bad=1
if [[ $bad -ne 0 ]]; then
    echo "cloud-doctor: NOT READY (see MISSING above; scripts/cloud-setup.sh installs the toolchain)" >&2
    exit 1
fi
echo "cloud-doctor: ready"
