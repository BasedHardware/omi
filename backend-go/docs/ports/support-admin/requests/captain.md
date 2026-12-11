# Request: captain decisions for `support-admin`

From lane `gp-40-support-admin`, 2026-12-11. For: the integration captain.

## 1. Register the unit and its exclusive paths

Unit `support-admin`. Exclusive paths under `backend-go`:

- `internal/api/supportadmin`
- `internal/adapters/supportadminstore`
- `cmd/apid/mount_support_admin.go`
- `cmd/parityd/unit_support_admin.go`
- `docs/ports/support-admin`
- `parity/corpus/support-admin`

The draft stays out of the generated apid mount inventory until `DESIGN OK`.

## 2. Record the Python-kept routes

Add the 16 routes of `backend/routers/support_ops.py` to the integration README as kept on Python, with the reason in `../DESIGN.md` "Subtract / Python-kept". They serve on the IAM-only `omi-support-api` service (`backend/support_api.py:56`), never on `apid`. No Go unit may claim `/v1/support/*` paths other than `/v1/support/lookup` and `/v1/support/trace`.

## 3. Move the nightly report job off the admin key

`POST /v1/admin/feedback/reports/generate-yesterday` (`backend/routers/feedback_admin.py:131-146`) is a Cloud Scheduler target that authenticates with the shared admin key. Route it to the scheduled-jobs lane as an `AuthInternalOIDC` task. Until then it is an operator with `X-Admin-User: scheduler:feedback-nightly`. Changing the scheduler's credential is an access change and needs David's approval of that exact change.

## 4. Cross-lane ports this unit waits on

| Route rows | Needs | Owner |
| --- | --- | --- |
| 1–2, 4–6, 10–15 (row 3 queries every plane) | `TargetState` on the pinned data plane; G2 target plane for `users/{uid}/...` reads; a cross-plane write fence for Slice 2 | apix, account deletion (`account-deletion-custody.md`) |
| 1 | subscription and monthly-usage projection | payments / users |
| 2 | conversations metadata-only window query | conversations-read |
| 10, 16–17 | chat message read and decrypt (`backend/database/chat.py` `decrypt_message_payload`) | chat |
| 11, 18 | private-bucket object read/write under the owner storage write gate | recording lifecycle |
| 12, 19 | chunk diagnostics page, ledger evidence, external write fence, enrolment flag | sync, flags |
| 4, 7 | Redis fair-use speech sets and stage cache keys | fair-use enforcement |

## 5. Evidence for two subtract candidates

The support owner should name the callers of:

- `GET /v1/support/lookup` and `/v1/support/trace` (`backend/routers/support.py`). These overlap support-service rows 21–23. If they have no callers, subtract them rather than port them.
- The tracking page behind the unauthenticated `GET /v1/fair-use/case/{case_ref}/status`. The page that consumes it was not found in this lane.

Also name the readers of `support_audit_log`, so the Go rows know whether they must keep writing it. Go rows omit `email_sha256` (SA-D15); say if a reader depends on it.
