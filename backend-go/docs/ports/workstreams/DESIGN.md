# Workstreams design for review

Go base `cb8d679e2d48898016d15ca0f98250a8a696b72d`.
Python oracle `a09850cd62db753029556299a53e7c46a9582b2a`.
Status: staged draft — approved for go-port/integration. Production read and write counts below describe operations in source. Emulator and production measurements are pending.

## Route inventory

| Route | Python handler | Storage and effects |
| --- | --- | --- |
| POST /v1/work-intents | `backend/routers/workstreams.py:61-86` | Resolve intent through a generation-scoped receipt, candidate and linked entities, then refresh the association index. `backend/database/workstreams.py:1236-1466` |
| GET /v1/workstreams/{workstream_id} | `backend/routers/workstreams.py:89-100` | Parent, matching action items, latest 100 events in ascending order, artifacts and checkpoints. Read cost grows with returned child rows. `backend/database/workstreams.py:585-619` |
| PATCH /v1/workstreams/{workstream_id} | `backend/routers/workstreams.py:103-125` | Read control, receipt and parent on a fresh mutation. Commit parent plus receipt together, then refresh the index. `backend/database/workstreams.py:683-722` |
| POST /v1/workstreams/{workstream_id}/events | `backend/routers/workstreams.py:128-150` | Read receipt and parent, append event and update latest sequence atomically. `backend/database/workstreams.py:724-786` |
| GET /v1/workstreams/{workstream_id}/events | `backend/routers/workstreams.py:151-171` | Sequence cursor with a bounded page. `backend/database/workstreams.py:1759-1768` |
| POST /v1/workstreams/{workstream_id}/artifacts | `backend/routers/workstreams.py:172-194` | Transactional artifact creation with related journal state and receipt. `backend/database/workstreams.py:787-927` |
| PATCH /v1/workstreams/{workstream_id}/artifacts/{artifact_id}/status | `backend/routers/workstreams.py:195-224` | Transactional status transition with related journal state and receipt. `backend/database/workstreams.py:928-1018` |
| GET /v1/workstreams/{workstream_id}/artifacts | `backend/routers/workstreams.py:225-239` | Bounded artifact page. `backend/database/workstreams.py:1806-1813` |
| PUT /v1/workstreams/{workstream_id}/checkpoints/{runtime_id} | `backend/routers/workstreams.py:240-270` | Transactional upsert with generation and receipt checks. `backend/database/workstreams.py:1019-1094` |
| GET /v1/workstreams/{workstream_id}/checkpoints | `backend/routers/workstreams.py:271-288` | Checkpoint collection read. `backend/database/workstreams.py:1829-1834` |
| POST /v1/workflow-migrations/task-goal-links | `backend/routers/workstreams.py:289-306` | Reserve receipt, process each link in a transaction reading task, goal and receipt state, then finalize. Cost grows with request size. `backend/database/workstreams.py:1467-1648` |
| POST /v1/focus-sessions | `backend/routers/focus_sessions.py:41-53` | One session write, with generated ID and UTC creation time. `backend/database/focus_sessions.py:40-53` |
| GET /v1/focus-sessions | `backend/routers/focus_sessions.py:56-80` | Descending time, stored-row offset, optional UTC day and capped refill scan. `backend/database/focus_sessions.py:109-158` |
| DELETE /v1/focus-sessions/{session_id} | `backend/routers/focus_sessions.py:83-91` | One existence read and one delete on success. `backend/database/focus_sessions.py:161-169` |
| GET /v1/focus-stats | `backend/routers/focus_sessions.py:94-100` | Aggregate up to 5,000 rows for the requested UTC day, defaulting to today. `backend/database/focus_sessions.py:172-214` |
| GET /v1/screen-activity | `backend/routers/focus_sessions.py:128-150` | Calls screen-activity storage with the requested day, limit and app filter. U-13 handoff. |
| GET /v1/screen-activity/summary | `backend/routers/focus_sessions.py:153-171` | Calls screen-activity summary with the same day boundary. U-13 handoff. |
| GET /v1/pending-work | `backend/routers/pending_work.py:37-55` | Scans attention candidates, pending conversations and sync-job projections. Apply ownership and Home projection settings. |
| GET /v1/attention-items | `backend/routers/pending_work.py:58-61` | Scan active items, read referenced conversation and retry claim, reconcile stale rows. `backend/database/processing_attention.py:193-235` |
| POST /v1/attention-items/seen | `backend/routers/pending_work.py:191-198` | Explicit IDs or active-item scan, then existence read and update per item. |
| POST /v1/attention-items/{item_id}/dismiss | `backend/routers/pending_work.py:219-225` | Existence read and update active and dismissed flags. |
| POST /v1/attention-items/retry-all | `backend/routers/pending_work.py:131-188` | Python handoff. |
| POST /v1/attention-items/{item_id}/retry | `backend/routers/pending_work.py:201-216` | Python handoff. |

## Implicit state

Use an authenticated owner and a deletion marker in each Firestore snapshot. Check workflow account generation as well as the deletion fence. Keep receipt scoping and hashing compatible with existing writes. Generate timestamps and IDs outside retried transaction callbacks. Treat focus stats' UTC date and Home's age cutoff as clock inputs. Preserve the legacy focus-session normalization and scan semantics at `backend/database/focus_sessions.py:56-158`.

## Crash and race table

| Trigger | Proposed behavior |
| --- | --- |
| Account deletion starts during a write | Fenced transaction rejects the write or retries against the current marker. |
| Same idempotency key arrives concurrently | Scope by owner, generation and operation. Return the committed result for matching content. Reject different content with 409. |
| Concurrent events | Advance the stored parent sequence with the event insert in the same transaction. |
| Import stops after processing some links | Reuse the reservation and resume from persisted per-link outcomes. Keep task and outcome updates atomic. |
| Crash after intent commit, before association refresh | Preserve the committed receipt. Replay must allow repair of the derived association index. |
| Focus delete races another delete | Read existence and delete in one fenced transaction. |
| Attention scan races retry or dismiss | Keep retry driving in Python. Re-read current item and any reconciliation predicates before committing an update. |

## Departures and handoffs

- Keep both attention retry routes in Python, including claim handling and background pipeline execution (`backend/routers/pending_work.py:68-129`). Route by method and path before Go mounting.
- Both screen-activity routes read the same logical collection through `backend/database/screen_activity.py:112-145,231`. Group reads, timestamp filtering and summary with U-13. Keep the public routes Python-owned pending a U-13 implementation. The advertised port map is absent at the Go base.
- Every fenced Firestore operation adds a deletion-marker read. Measure that overhead in the recorder. Include scan reads, skipped offset rows, retried transactions and reconciliation writes in cost accounting.

## Captain requests

See [composition and ownership](requests/composition.md).

## Staged implementation coverage

Fifteen routes are present in the draft unit. The work-intent POST, detail GET,
task-goal link import POST, and pending-work GET still need the interfaces in
[the composition handoff](requests/composition.md). The workstream PATCH
commits canonical state and its receipt and accepts an association refresh
port. The binary composition still needs an implementation of that port.
