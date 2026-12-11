# Request: response shapes and policy questions the shell has to settle for this unit

To: `gp-01-apix` and `gp-00-captain`. From: `gp-14-telemetry`.

The unit is written against the `apix` types on the integration branch. These are the
places where Python's wire behaviour needs something the types do not carry yet. Each has
a replayed FastAPI vector in `internal/api/telemetry/testdata/http.json`; thirteen of the
ninety-two vectors are skipped in `TestHandlersAnswerAsTheFastAPIRoutersDo` as
shell-owned, for the reasons below.

| # | Python | What the unit does today | What it needs |
| --- | --- | --- | --- |
| 1 | `GET` and `POST /email/unsubscribe` answer `text/html` pages, `200` and `400` (`routers/email_preferences.py`) | `Output{Body: page string, Header: content-type}` and `Error{Detail: page, Header: content-type}` | a way for `Output` and `Error` to carry a body the shell writes as it is when the content type is not JSON. Today the page would be JSON-encoded |
| 2 | The telemetry operator routes refuse a missing or wrong `X-Admin-Key` with `403 {"detail":{"code":"telemetry_forbidden","message":"admin key required"}}` (`routers/client_telemetry.py:50-56`) | declares `AuthAdminKey`; the shell would answer its own admin denial | a per-route admin header name and denial body, or agreement that the shell's body replaces it (then a departure for the captain to assert) |
| 3 | The announcement admin routes take the key in the `secret-key` header, answer `403 {"detail":"You are not authorized to perform this action"}` for a wrong key and `422` when the header is absent (`routers/announcements.py:213-215`, `:252`) | declares `AuthAdminKey` | the same per-route header name; the absent-header `422` becomes the shell's `403` (DESIGN T11) |
| 4 | A batch over 128 KiB is `413 {"detail":{"code":"telemetry_too_large","message":…}}`; a beacon over 64 KiB is `413 {"detail":{"code":"too_large"}}` | `MaxBodyBytes` is twice the contract limit and the handler answers the contract's own 413 | either keep that (the shell's `413 {"detail":"Request body too large"}` then only guards against bodies over twice the limit), or a unit-defined 413 body so `MaxBodyBytes` can be the real limit |
| 5 | The batch and fleet limits answer with the contract's bodies and `Retry-After` (`429 {"detail":{"code":"telemetry_rate_limited",…}}`, `429 {"detail":{"code":"rate_limited"}}`), and the fleet limit is spent before the body is read | both declare `RateLimit{Subject: SubjectCustom, Outage: OutageRefuse}` and enforce in the handler (Firestore document for batches, Python's Lua script for fleet) | confirmation that `SubjectCustom` means "the unit enforces it" and passes `CheckPolicies` against the manifest's `uid fail_closed` |
| 6 | `POST /email/unsubscribe` has manifest auth `public`; its caller is identified by the token | `Auth: AuthSignedToken`, `Verify`, `Deletion: GateNone`; the adapter's fenced write is the deletion check (T2) | confirmation that `AuthSignedToken` with `GateNone` mounts, and that a `Verify` refusal may carry a header and an HTML body (row 1) |
| 7 | `POST /v1/mobile/feedback` uses `get_current_user_uid` like every other user route (`routers/mobile_feedback.py:60`), which accepts the `<ADMIN_KEY><uid>` bearer | follows the manifest, which lists only `firebase_id_token` | a ruling: is the manifest right? The parity cases authenticate with the test bearer, so with `AuthFirebaseUser` alone every feedback case fails at auth |
| 8 | A store fault on an announcement list is answered `200 []` (DESIGN T8) | counts it on the unit's own series | an `Output.Reason`, so the request counter can carry it. Optional |
| 9 | `json_invalid` errors carry the decoder's byte offset in `ctx` | `apix.BadJSON(offset)` | nothing, if the shell formats `ctx.error` as pydantic does; the vectors compare type, loc and msg only |
| 10 | Routes 13 to 22 are on the manifest's legacy-missing list | policy first stated in `routes.go`: public lists `AuthNone`/`GateNone`/`SurfaceFirstPartyApp`, user routes the standard user policy, admin routes `AuthAdminKey`/`SurfaceAdmin`; all `DomainUserProfile` | review of those ten policies; nothing else states them |

None of these blocks the unit's own tests. Rows 1, 2, 3 and 7 decide parity cases.
