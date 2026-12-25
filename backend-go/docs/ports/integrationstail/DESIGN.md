# integrationstail

Dark HTTP unit. No binary registration, network provider, worker, migration or scheduler is included.

## Route audit

Base `origin/main` at `a9406ce70c`. Parsed the router decorators under `backend/routers/` and compared literal method and path pairs with the 13 registrations from `git show origin/lane/cloud-w6-wave4-part-a:backend-go/internal/api/integrations/unit.go` at `318c9da1ee`. Of 29 Python pairs, eight belong to gp-36. TestRouteDifference asserts exactly the other 21 including cardinality. Zero collisions. No Google authorization callback occurs in these six files.

| Method and path | Python decorator | Owner |
| --- | --- | --- |
| `POST /v1/calendar/meetings` | `calendar_meetings.py:52` | integrationstail |
| `POST /v1/calendar/meetings/reconcile` | `calendar_meetings.py:118` | integrationstail |
| `GET /v1/calendar/meetings/{meeting_id}` | `calendar_meetings.py:140` | gp-36 |
| `GET /v1/calendar/meetings` | `calendar_meetings.py:167` | gp-36 |
| `GET /v1/calendar/onboarding/status` | `calendar_onboarding.py:62` | gp-36 |
| `POST /v1/calendar/onboarding/skip` | `calendar_onboarding.py:73` | integrationstail |
| `POST /v1/calendar/onboarding/reset` | `calendar_onboarding.py:88` | integrationstail |
| `GET /v1/calendar/google/calendars` | `google_calendar.py:92` | integrationstail |
| `PUT /v1/calendar/google/calendars` | `google_calendar.py:99` | integrationstail |
| `GET /v1/calendar/google/events` | `google_calendar.py:195` | integrationstail |
| `GET /v1/calendar/capture-gaps` | `google_calendar.py:274` | integrationstail |
| `POST /v1/import/limitless` | `imports.py:59` | integrationstail |
| `POST /v1/import/transcripts` | `imports.py:121` | integrationstail |
| `GET /v1/import/jobs` | `imports.py:267` | gp-36 |
| `GET /v1/import/jobs/{job_id}` | `imports.py:311` | gp-36 |
| `POST /v1/import/jobs/{job_id}/cancel` | `imports.py:357` | integrationstail |
| `DELETE /v1/import/jobs/{job_id}` | `imports.py:387` | integrationstail |
| `DELETE /v1/import/limitless/conversations` | `imports.py:402` | integrationstail |
| `POST /v1/messaging/link-proofs` | `messaging.py:27` | integrationstail |
| `GET /v1/messaging/links` | `messaging.py:42` | gp-36 |
| `DELETE /v1/messaging/links/{link_id}` | `messaging.py:68` | integrationstail |
| `PATCH /v1/messaging/links/{link_id}` | `messaging.py:79` | integrationstail |
| `POST /v1/messaging/webhooks/{adapter_id}` | `messaging.py:112` | integrationstail |
| `GET /v1/x/oauth-url` | `x_connector.py:71` | integrationstail |
| `GET /v1/x/connection-status` | `x_connector.py:77` | gp-36 |
| `GET /v1/x/posts` | `x_connector.py:82` | gp-36 |
| `POST /v1/x/sync` | `x_connector.py:99` | integrationstail |
| `POST /v1/x/disconnect` | `x_connector.py:107` | integrationstail |

## Implicit state

User routes use Firebase and the deletion gate. Non-messaging routes also allow admin impersonation. A signed provider request has no implicit owner. The verifier receives the bounded original bytes and headers. Provider bindings must fail closed, check call lifetime, enforce deletion at their own commit, use Call.Operation for admission and expose only safe Python errors.

The clock is injected. Naive timestamps are UTC. Device snapshots contain at most 5,000 IDs and cover only the next 31 days. The Google selection key is a digest of the primary account ID (`backend/utils/google_calendar_identity.py:6`). No credential belongs in logs.

## Side-effect ledger

| Surface | Local effects | Required provider effects |
| --- | --- | --- |
| Meetings | Fenced lookup by source and event, merge legacy or deterministic ID (`backend/database/document_ids.py:22`), clear removed_at and ignore client provenance. Mark missing future events by page. | None |
| Onboarding | Merge flags in users/{uid}/integrations/google_calendar. Reset clears reauth flags. | None |
| Google | Limit selection to 10/min per UID, compare catalog, retain unavailable prior IDs, update existing user only. Project at most 500 conversation intervals with 24h padding. Exclude declined, tentative, all-day, over-eight-hour and covered events (10s overlap). | Catalog and events resolve credentials, normalize attendance and event times, report sync telemetry and retry once on expiry. Invalidate catalog after selection. |
| Upload | Bound a single multipart file to 100 MiB. Check extension and transcript origin before spending quota. Transcript limiter 30/hour fail closed. | Imports.Start reserves monthly quota, creates pending job, stages and admits background work. Map quota failure to 503, exhaustion to 429, staging failure to 500 and dispatch failure to 503. Compensate failed admissions (`imports.py:155–225`). |
| Jobs | Fenced root import_jobs transaction checks uid and active status. Cancel writes status and reason. Delete finished jobs only. Limitless conversation delete returns zero by design (`imports.py:416–421`). | None |
| Messaging | Proof rate 120/hour. Settings update owner mirror and identity together. Webhook admission requires verification and returns 202. | Messaging.Mint checks access, capacity and proof expiry (403/409/503). Unlink must verify owner, revoke generation, release seats and lines before recursive cleanup (`backend/database/messaging.py:265–304`). Webhook verifies signature and admits deduplicated work. |
| X | The retired sign-in answers with a fixed refusal. Disconnect clears credentials and removes registry membership in one fenced write. | Sync imports public posts for a confirmed or saved handle, saves the connection and supplies counts. No LLM execution here. |

## Crash and race table

| Interleaving | Durable result and recovery |
| --- | --- |
| Concurrent meeting submissions | Same deterministic key. Transaction retries repeat lookup and preserve creation time. A committed reconciliation page survives interruption. Replaying skips tombstones. |
| Selection commits before cache invalidation fails | Preference survives. Retry invalidation or reload after expiry. Account key isolates a switch. |
| Worker finishes during cancellation | Transaction retries, observes terminal job and refuses with 409. Wrong owner gets 403. |
| Upload or link provider interrupted | Provider must reconcile reservations and staged bytes or resume cleanup. No in-process goroutine is a receipt. |
| Webhook redelivery | Provider verifies each delivery and owns stable event deduplication. |

## Dark boundary

Tests use the HTTP kit, real Firestore and deterministic provider implementations. Live provider behavior, recursive cleanup, quota accounting and worker execution remain composition dependencies. Explicit body ceilings and generic malformed-input details are Go boundary choices. The X registry update is a stronger atomic operation than Python's separate calls.
