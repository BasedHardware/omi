#!/bin/bash
# Run from backend-go with an optional --check. Always create private databases.
set -euo pipefail
cd "$(dirname "$0")/../../../backend"
unset TEST_DATABASE_URL FIRESTORE_EMULATOR_HOST
export TEST_FIRESTORE_REQUIRED=1
../backend-go/scripts/with-postgres.sh ../backend-go/scripts/with-firestore.sh bash -c "$(cat <<'RECORD'
set -euo pipefail
export DIRECTORY_PG_DSN="$TEST_DATABASE_URL" CELLS_PG_DSN="$TEST_DATABASE_URL"
for migration in database/directory/migrations/000{1,2,3}_*.sql database/cells/migrations/000{1,2,3}_*.sql
do
    psql "$TEST_DATABASE_URL" -Xq -v ON_ERROR_STOP=1 -f "$migration"
done
psql "$TEST_DATABASE_URL" -Xq -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO spaces(space_id,created_at,updated_at) VALUES ('uid-test-w1',0,0);
INSERT INTO memberships(space_id,uid,created_at) VALUES ('uid-test-w1','uid-test-w1',0);
INSERT INTO space_heads(space_id,next_seq,updated_at) VALUES ('uid-test-w1',0,0);
SQL
export PYTHONPATH=../backend-go
.venv/bin/python -m parity.port_goldens record --unit spaces --dir ../backend-go/cmd/apidreplay/testdata/spaces "$@"
RECORD
)" record-spaces "$@"
