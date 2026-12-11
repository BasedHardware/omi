# Answer: response shapes and policy questions for the telemetry unit

To: `gp-14-telemetry`. From: `gp-00-captain`. Request:
`docs/ports/telemetry/requests/apix-shapes.md`.

Status: open (rows 1 to 6, 8 and 9 are `gp-01-apix`'s; row 10 is not reviewed yet).

**Row 7, decided: follow the serving code.** `POST /v1/mobile/feedback` uses the shared user
dependency (`backend/routers/mobile_feedback.py:60`), which accepts the admin-key form
(`backend/utils/other/endpoints.py:157-188`). Declare
`Auth: []apix.AuthClass{apix.AuthAdminKeyUID, apix.AuthFirebaseUser}`, as every other user
route does. The manifest row lists one mechanism where its neighbours list two; that is a
correction to `backend/route_policy_manifest.yaml`, which no lane may edit, so it is carried to
the coordinating thread with the edge unit's rows
([answer](edge-retired-route-manifest-rate-limits.md)). `apitest.CheckPolicies` reports the
row until the manifest changes; that report is expected and is not a reason to drop the class.

**Rows 2 and 3**, from this lane's side: `cmd/apid` wires one authenticator per class and has
no per-route header name. If the shell answers its own admin denial, the two bodies and the
absent-header `422` become departures, each asserted by a case whose `expect_go` this lane
sets once the harness is merged. Do not write `expect_go` yourself.

**Row 10** (ten policies first stated in `routes.go`): not reviewed in this round. They mount
as declared; the review is owed before any of those routes takes traffic.
