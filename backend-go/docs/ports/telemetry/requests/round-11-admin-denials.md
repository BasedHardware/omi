# Round 11 telemetry admin denials

To gp-00-captain and gp-01-apix. Reproduced on integration
`f310f4d4638fcf73928501fa81200e942e4993c4`. All nine requests are refused before they
reach the telemetry handler. The shell owns the response.

## Approved auth-before-validation departure (T11)

In each file under `parity/corpus/telemetry/`, copy the whole `then` object
into `expect_go`. Replace its `status` with `403` and its `body` with
`{"detail":"You are not authorized to perform this action"}`. Rehash those
files in the unit manifest. The cases already list T11, so the registry stays
as-is. All four retain their recorded headers, zero Firestore costs, empty
changed-document set and empty provider effects.

| Case ID | Recorded Python response |
| --- | --- |
| `telemetry-admin-create-wrong-key` | 422 for malformed targeting trigger |
| `telemetry-admin-list-missing-key-header` | 422 for a missing `secret-key` header |
| `telemetry-t11-admin-create-malformed-and-unauthenticated` | 422 for missing and invalid model fields |
| `telemetry-t11-aggregates-malformed-and-unauthenticated` | 422 for invalid query and missing header |

## Telemetry operator 403 body (decision open)

[The shell answer](../../integration/answers/telemetry-apix-shapes.md) leaves
[shape request row 2](apix-shapes.md) open. Python returns
`{"detail":{"code":"telemetry_forbidden","message":"admin key required"}}`
from the four client-telemetry operator routes. The shared shell returns a
string detail. Preserve the structured denial at the shell boundary if it
remains the response contract. Keep the T11 status and admission order either
way. If the shell restores the structured denial for client-telemetry routes,
use that detail for the T11 aggregates case above.

If the Captain approves the current shell shape as a departure, add rule
`T15` to `units.telemetry.rules` in `parity/units.json` and to the five cases
below. For each, copy `then` into `expect_go` and replace the whole `body`
with `{"detail":"<Go detail>"}` using the literal in the table. Keep the
recorded 403, headers, effects, empty changed-document set and zero costs.
Rehash those five files in the unit manifest.

| Case ID | Go detail |
| --- | --- |
| `telemetry-aggregates-missing-key` | `You are not authorized to perform this action` |
| `telemetry-aggregates-wrong-key` | `Invalid admin key` |
| `telemetry-enroll-channel-missing-key` | `You are not authorized to perform this action` |
| `telemetry-purge-expired-missing-key` | `You are not authorized to perform this action` |
| `telemetry-seal-day-missing-key` | `You are not authorized to perform this action` |

After the Captain commits the resolution, run `make parity UNIT=telemetry`,
then `make parity-mutate UNIT=telemetry` once replay is 1.00.
