# Workstreams D4 route inventory

This package registers no routes in apid by itself. The integration composition
provides Focus, Attention, Events, Artifacts and Checkpoints. It yields 14
routes. Gate by method and path because attention listing can write.

The Python routers in backend/routers/{focus_sessions,pending_work,workstreams}.py,
their models and the storage implementations in backend/database/{focus_sessions,
processing_attention,workstreams}.py match the integration corpus revision
`6b5014f8b5` at main `a4d6bca7aa`.

## D4 admission at bc6ed5f363

The complete composition includes the optional PATCH below, for 15 routes.
All 15 require the write gate. Python's `require_canonical_task_user` delegates
to `get_current_user_uid`, which can register a device before validation.
The following five handlers only read after authentication.

## Handler reads

| Route | Reads |
| --- | --- |
| GET /v1/focus-sessions | Newest first, optional UTC date, stored offset, limit 100 by default and 1000 maximum. |
| GET /v1/focus-stats | Aggregate up to 5000 sessions for a UTC day, defaulting to today. |
| GET /v1/workstreams/{workstream_id}/events | Ascending sequence after the exclusive cursor, default 100 and maximum 500. |
| GET /v1/workstreams/{workstream_id}/artifacts | Newest first, default 100 and maximum 500. |
| GET /v1/workstreams/{workstream_id}/checkpoints | All runtime checkpoints in document order. |

## Write gate

| Route | Effects |
| --- | --- |
| POST /v1/focus-sessions | Create a session with a generated UUID and UTC timestamp. |
| DELETE /v1/focus-sessions/{session_id} | Check existence and delete, returning 404 if absent. |
| GET /v1/attention-items | Read active rows, conversations and retry claims. Deactivate resolved or expired rows. Hide aged failures before counting unseen items. |
| POST /v1/attention-items/seen | Mark existing IDs seen. Selecting all also runs reconciliation without hiding aged items. |
| POST /v1/attention-items/{item_id}/dismiss | Mark dismissed and inactive, returning 404 if absent. |
| POST /v1/workstreams/{workstream_id}/events | Append once per scoped key and advance parent sequence and progress. |
| POST /v1/workstreams/{workstream_id}/artifacts | Check evidence and predecessor, update version head, supersede predecessor and journal creation. |
| PATCH /v1/workstreams/{workstream_id}/artifacts/{artifact_id}/status | Validate transition, journal changes and preserve no-op receipts. |
| PUT /v1/workstreams/{workstream_id}/checkpoints/{runtime_id} | Match runtime, enforce journal bounds and save monotonic progress. |

## Python handoffs

PATCH /v1/workstreams/{workstream_id} is an additional write declared only
when both Workstreams and Association ports are supplied. Keep it on Python
until the index refresh is wired. Python also owns workstream detail, work
intents, task-goal link import, pending work, both screen-activity reads and
both attention retry operations.

## Implicit state

Each transaction reads the authenticated owner's deletion marker. Journal,
artifact and checkpoint writes require Idempotency-Key and X-Account-Generation.
The clock supplies UTC dates and timestamps. Attention uses the configured
Home cutoff and non-retryable expiry flag. Live retry leases prevent aging.

## Crash and race table

| Trigger | Outcome |
| --- | --- |
| Deletion starts during a transaction | The marker read forces a retry or refusal. |
| Concurrent journal appends | Parent updates serialize sequence allocation. Matching retries return the existing event. |
| Lost artifact or checkpoint response | The receipt commits with the change. Replay returns the saved result or 409 for different content. |
| Attention scan races a retry or dismissal | Each page reads current claims and conversations before committing reconciliation. |
| Seen request stops between IDs | Retrying repeats idempotent updates. |
| Focus create response is lost | A new request generates another UUID and can create a duplicate session. |
