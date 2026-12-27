# pipelinehttp

Dark HTTP unit at Python revision e3483f333da38d49c2adb821e5837684e258628b.
Only tests compose the unit. There is no apid registration, queue consumer, migration or live provider binding.

## HTTP contracts

Citations in this table are relative to backend/routers. OIDC roles are verified audience and invoker pairs. A service token has no tenant. Authentication happens before decoding. The three user routes require Firebase or admin-key UID and the shell deletion gate. The two list policies use the fail-open UID limits in backend/utils/rate_limit_config.py.

| Method | Path | Identity | Python declaration | Success body |
|---|---|---|---|---|
| POST | /v2/batch-pipeline/pull | worker | batch_pipeline.py:98 | leases |
| POST | /v2/batch-pipeline/heartbeat | worker | batch_pipeline.py:107 | accepted IDs |
| POST | /v2/batch-pipeline/complete | worker | batch_pipeline.py:121 | accepted boolean |
| POST | /v2/batch-pipeline/fail | worker | batch_pipeline.py:130 | accepted boolean |
| POST | /v2/batch-pipeline/recover-quarantine | recovery | batch_pipeline.py:141 | status |
| POST | /v2/batch-pipeline/redrive-dead | worker | batch_pipeline.py:197 | accepted boolean |
| POST | /v2/batch-pipeline/requeue-quarantined | worker | batch_pipeline.py:206 | accepted boolean |
| POST | /v2/batch-pipeline/requeue-record | worker | batch_pipeline.py:221 | accepted boolean |
| POST | /v2/batch-pipeline/shadow-recover | shadow | batch_pipeline.py:233 | status |
| POST | /v2/batch-pipeline/shadow-project | shadow | batch_pipeline.py:251 | projection report |
| POST | /v2/batch-pipeline/commit-wake | shadow | batch_pipeline.py:260 | accepted count |
| POST | /v2/batch-pipeline/reconcile | worker | batch_pipeline.py:273 | reconciled |
| GET | /v2/batch-pipeline/metrics | worker | batch_pipeline.py:279 | Prometheus text |
| POST | /v2/batch-pipeline/authorize-compute | worker | batch_pipeline.py:290 | allowed, retry_after, held_reason |
| POST | /v2/batch-pipeline/provider-stt/run | provider | batch_provider_stt.py:114 | status, reason |
| POST | /v2/enrichment/run | enrichment | enrichment.py:135 | status and reason or final-pass outcome |
| POST | /v2/enrichment/sweep | enrichment | enrichment.py:359 | swept and counts |
| POST | /v1/conversation-finalization-jobs/run | finalization | conversation_finalization.py:112 | disposition |
| POST | /v1/conversations/{conversation_id}/mutations | user | conversation_mutations.py:18 | immutable acknowledgement |
| POST | /v1/conversations/task-presence | user | conversation_tasks.py:25 | presence |
| POST | /v1/conversations/with-tasks/page | user | conversation_tasks.py:45 | items, next_cursor, partial |
| POST | /v1/conversations-v3/reconcile | sync | conversations_v3_tasks.py:95 | outcome |
| POST | /v1/conversations-v3/memory | sync | conversations_v3_tasks.py:162 | outcome |
| POST | /v1/conversations-v3/sweep | sync | conversations_v3_tasks.py:189 | enqueued, backfill_started |
| POST | /v1/conversations-v3/backfill | sync | conversations_v3_tasks.py:202 | partition report |
| POST | /v1/conversations-v3/legacy-users | sync | conversations_v3_tasks.py:224 | measurement |

Python also exposes `POST /v1/conversations-v3/sweep-transcript-parts` for Scheduler after this
snapshot. It uses the sync identity and returns `outcome`. This route stays on Python.

## Implicit state

- batch_pipeline.py:31–65 selects worker audience and worker SA, recovery audience and sync invoker for paid recovery, or recovery audience and worker SA for shadow and commit hints. Provider uses batch_provider_stt.py:34–44. Enrichment uses enrichment.py:72–82. Finalization and v3 use distinct dependencies at conversation_finalization.py:115 and conversations_v3_tasks.py:96. Supply only configured apix.InternalOIDC instances to OIDC. Each successful verification grants its own scope. A plain internal principal without verified scopes is refused.
- Batch bodies forbid extra keys and check dev/prod against the injected stage. The capacity clock expires after 15 seconds. ComputePolicy checks priced units outside Firestore transactions within a 4–8 second budget. Admission re-reads owner, duration and live token before sealing. See backend/utils/batch_pipeline/admission.py:85–104,147–188,273–292. The service clock drives leases and signed cursor expiry. Cloud Tasks retry counts advance failure budgets. Lease tokens are random and distinct from stable provider operation IDs.
- Provider and enrichment wakes are exact envelopes. Malformed deliveries return 400. Ordinary malformed finalization is acknowledged as dropped. Legacy sync_reprocess shares the enrichment row. Expected retries return 409. Targeted v3 busy deliveries retry while plain background reconcile returns the outcome. Memory lock contention returns 409 `locked`. See conversation_finalization.py:121–165 and conversations_v3_tasks.py:59–92,162–186.

## Side-effect ledger

| Operation | Reads | Writes and external boundary |
|---|---|---|
| Batch worker | Stage jobs, FIFO, privacy generation and deletion markers | Lease, heartbeat, retry, admission stamp or result under token CAS. See backend/utils/batch_pipeline/scheduler.py:199–225,929–963,1002–1018 and backend/database/batch_pipeline_record_dead_letter.py:9–25. |
| Recovery and shadow | Stage jobs or shadow_jobs with nested item and reservation | Claim before BlobStore.Read or PipelineExecutor.Execute. Projection consumes its reservation once. Commit hints are deduplicated before TaskDispatcher.Dispatch. |
| Outboxes | sync_reprocess_outbox, stage provider_stt_outbox and speaker_final_pass_outbox | Claim only current wake and settle only owned lease. A rotated wake survives old completion. Early deliveries rotate the token before requesting a replacement. Configured fresh-queue demotion preserves the handler identity. See backend/database/outbox_firestore.py:509–545 and backend/database/outbox_provider_stt.py:310–340. |
| Finalization | conversation_finalization_jobs and account_deletions | Redis SET NX with stage-prefixed key, compare-delete and TTL. Firestore generation, engine, owner epoch, claim epoch and attempts fence settlement. See backend/database/conversation_finalization_jobs.py:1006–1071. |
| Mutation | users/uid/conversations/cid and mutation_receipts/SHA256(client ID) | Same commit patches title or star and creates the receipt. Re-read the receipt version for a real change. Preserve the source revision on no-op. See backend/database/conversation_mutations.py:58–76,139–245. |
| Task lists | Fenced tenant snapshot, parent visibility, action_items membership | No writes. HMAC cursor binds filters, tenant, age and exact raw position. See backend/database/conversation_task_links.py:73–121 and backend/utils/conversations/task_filter.py:59–101. |
| V3 | Per-owner marker and conversations_v3_backfill_runs | Named task retries share a hashed owner receipt under pipeline_task_receipts. Partition leases and resume epochs fence run progress. Provider work and sweep plans enter the executor, named wakes enter the dispatcher. See backend/utils/conversations/v3/backfill.py:340–370,405–486. |
| Maintenance | Metrics mode, sweep or reconcile inputs | Executor supplies observations, counts and proposed wakes. GET metrics can request periodic maintenance. No background goroutine detaches from apix.Call. |

## Boundary with workerd

cmd/workerd owns PostgreSQL queue admission, claim renewal, shutdown, finalization handlers, summary repair, quiet recovery and its own health and metrics listeners. This package imports none of those families. HTTP delivery is on the Python side of the ownership fence at backend/models/finalization_owner.py:56–60. Legacy rows with neither field and explicit python rows with a positive integer epoch may proceed. Pending or Go ownership never grants this unit a lease. Neither the Redis lock nor an OIDC principal transfers ownership. A sweep must have one enabled owner before any rollout.

## Crash and race table

| Interleaving | Durable behavior |
|---|---|
| Owner changes after lookup | The projected hint grants no authority. A transaction reads the actual owner again and aborts on mismatch. |
| Deletion begins during work | Claim and settlement each read the marker. A marker change during commit forces transaction retry. No provider call occurs in a transaction callback. |
| Duplicate lease or wake | Busy, stale, or terminal response. Repeating an identical completion is accepted, a different result is refused. |
| Process dies after a paid call | A later claim must reuse the operation ID. Exactly-once billing requires executor-side reconciliation of that ID. |
| Mutation commits before reply | Same intent replays the receipt even after later edits. ID reuse returns 409. A stale revision also persists a conflict. |
| Finalizer loses its epoch | Completion conflicts. Redis compare-delete cannot release a successor's lock. Cancellation leaves the lock to expire. |
| Scan meets its bound | A continuation preserves the last examined row, including hidden candidates. Invalid scope or signature returns 400. |

## Dark-unit limits

The tests exercise local HTTP handlers and real emulator transactions. The executor, blob reader, dispatcher and OIDC token validator are injected. They provide no production transport here. The batch candidate scan is bounded and respects linked queue heads. It does not simulate the complete fleet-wide DRR fairness controller. Required paid admission fails closed without a matching reservation. Task search uses the projected title and overview locally. External search ranking, paid-lock healing, full conversation rendering, rollout-specific maintenance and production provider parity remain unverified. Keep this unit unmounted.
