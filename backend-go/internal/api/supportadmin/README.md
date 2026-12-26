# Support admin

Slice 1 inspection behavior and route declarations. See [DESIGN](../../../docs/ports/support-admin/DESIGN.md) and the [staging handoff](../../../docs/ports/support-admin/WIRING.md).

| Rule | Test |
| --- | --- |
| Existing restrictions stay in force through the deadline. Expired stages follow the configured decay path and legacy warnings get a bounded window. | `TestReadTimeFairUseDecay` |
| Operator admission, audit ordering, target refusal, response projections, limit and Slice 1 route inventory | HTTP tests in [supportadminstore](../../adapters/supportadminstore/route_test.go) |

## Fair-use HTTP

`fair-use` in cmd/apid exposes three read-only dashboard lookups and two full-mode status GETs.
Only the user status request records client activity. Both status requests can advance an
expired stage, then invalidate Redis. A legacy warning without a deadline may acquire one
without invalidating the stage. See `TestReadTimeFairUseDecay` and `TestStatusNumericTypes`.

`TestFairUse` in cmd/apidreplay compares the five routes with Python HTTP, changed Firestore
documents and Redis keys. The public case limit uses the socket peer, a process-local
60-second window and the Python 429 response. The dashboard verifies X-Admin-Key through
the shared audited authenticator. To refresh the fixtures from backend-go, run

```sh
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONHASHSEED=0 PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit fair-use --dir ../backend-go/cmd/apidreplay/testdata/fair-use --jobs 3)
./scripts/with-redis.sh ./scripts/with-firestore.sh go test -race ./cmd/apidreplay -run '^TestFairUse$'
```

Use a single authoritative Firestore database, the existing fair_use_state group index
(stage ascending, updated_at descending), the fair_use_events group index (case_ref)
and the shared Redis meters. Match the Python FAIR_USE settings and ADMIN_KEY.
Keep this unit out of rollout until the directory, BYOK and recovery paths have been
checked for the intended traffic.

## Caller decisions

* app/lib/backend/http/api/users.dart and web/frontend/src/app/case use the status APIs.
  Retain the dashboard GETs. The identically named Next.js routes access Firestore directly.
* backend/scripts/support/cli.py calls the Firebase lookup and trace endpoints.
  The separate support bot is covered in the adminopstail README.
* No active caller was found for feedback event context or the deprecated referral redirect.
  Retire the Python endpoints after checking historical links with their owners.
* Keep the local fixtures on the harness app. scripts/dev-harness/chat-first-e2e-fixture.sh
  and desktop/macos/Desktop/Sources/Automation/MemoryReviewFixture.swift exercise them.

## Firebase support CLI

The full-mode support-cli unit resolves one exact email with Identity Platform after
checking supportData. Successful GETs create one support_audit_log record. Use
FIREBASE_AUTH_EMULATOR_HOST on loopback alongside Firestore in local runs.
A missing Auth emulator leaves email resolution unavailable. Validate the single
database and hourly usage configuration before rollout.

Refresh all four support recordings from backend-go with

```sh
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens.support_roles)
./scripts/with-firestore.sh go test ./cmd/supportd ./internal/adapters/{adminopstailstore,supportadminstore} -run TestPythonSupport
```

## Mobile device ticket read

device-diagnostics-read independently serves the Python ticket route with
X-Admin-Key and the shared ADMIN_KEY verifier. The verifier records admin
attribution. Storage resolves the ticket index once and checks the owner-bound
object name before opening the bundle. Grant get on the diagnostics prefix of
BUCKET_PRIVATE_CLOUD_SYNC. A successful read performs two metadata checks and
two downloads. No signed URL is returned.

Use the mobile upload recording command in ../adminopstail/README.md with
device-diagnostics-read in both places. Replay with TestDeviceTicket.
