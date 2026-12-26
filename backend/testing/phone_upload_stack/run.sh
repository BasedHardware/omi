#!/usr/bin/env bash
# Run the phone's upload code against the real API. Firebase owns a private Firestore emulator.
set -euo pipefail
root="$(cd "$(dirname "$0")/../../.." && pwd)"
export TEST_FIRESTORE_REQUIRED=1 PYTHONPATH="$root/backend"
with_postgres=()
[[ " $* " != *" --go "* ]] || with_postgres=(bash "$root/backend-go/scripts/with-postgres.sh")
exec ${with_postgres[@]+"${with_postgres[@]}"} bash "$root/backend-go/scripts/with-firestore.sh" "$root/backend/.venv/bin/python" -m testing.phone_upload_stack.run "$@"
