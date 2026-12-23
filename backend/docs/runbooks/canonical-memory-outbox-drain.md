# Canonical memory delivery canary (SCA-6637)

**Paused.** No scheduler, deployment, or production credentials ship with this worker. Do not run maintenance or substitute production users for fixtures. The canary uses point reads exclusively. It never discovers historical rows.

## Before activation

Obtain separate rollout approval. Verify existing Scheduler and runtime bindings, project, database (`omi-uc1`), provider targets, embedding configuration, and indexes. Exercise contention, interruption, and recovery in the emulator first. Require a metered client covering every adapter, transaction retry and query, and enforce a 10-second provider deadline including retries. The worker reserves capacity up front. Reservations alone cannot bound downstream RPCs. Block activation if actual costs or deadlines cannot be bounded.

Reserve 20,000 read units once against the shared 8M rolling daily limit, including other recovery work. Allocate 12,000 for delivery (100 per event), 1,000 for discovery, 6,000 for verification and 1,000 for control. Reject the next RPC before exceeding its allowance. Never refill a crashed batch.

## One controlled window

After activation approval and the checks above, mount an independently approved file with one test UID per line. From the backend runtime invoke `python -m jobs.canonical_memory_outbox_drain --test-uids-file /run/secrets/canary-uids` once per released slot. The command uses the runtime Firestore client. It never releases a slot. Set `CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED=false` to stop new invocations before client creation. The switch defaults on for explicit invocations. To halt an active run set the control phase to `paused` and reconcile in-flight work. The server-owned `memory_outbox_drain/canary` document holds a UTC Firestore timestamp `starts_at`, `next_slot` initially zero, `phase` initially paused, `reserved_reads` of 20000, `delivery_reads_reserved` initially zero and six immutable `batches`. Each batch map contains an `events` list of exact `uid`, `event_id`, and boolean `expired` entries. Use paired recent projection/vector events and controlled expired fixtures. Exclude barriers and superseded revisions. Do not log identifiers or content.

Release only the current slot by setting phase to `ready` after verifying prerequisites and the previous slot's results. Each of six five-minute starts accepts up to 16 recent events and four expired fixtures. The reservation closes admission atomically. A clean slot ends at `awaiting_verification`. Any delivery error, invalid lease, fence change, missing candidate, or deadline failure stops the slot. Disable scheduling on any error, missed slot or budget discrepancy. A killed process may leave `running`. Never clear that state while an execution could still be active.

For interrupted work inspect `next_slot - 1`, `run_id` and the zero-based next index `checkpoint`. Reconcile that entry against its event and both providers since acknowledgement can precede the checkpoint. Skip confirmed deliveries. Respect live leases, retry availability and deletion markers. After correction use a newly approved reservation with only unresolved work and fresh fixtures. Never rewind the counter or reset leases.

## Readback

Verify expected revision or absence independently in Typesense and Pinecone within 60 seconds of acknowledgement. Measure commit to correct `search_canonical_memories` result or disappearance including scheduling. Stop on any mismatch at deadline, any latency over 10 minutes, or p95 above six minutes. Require 100% convergence, at least 40 distinct recent changes across five accounts and three ticks, five edits, five deletes and ten expired reclaims. A short sample blocks expansion. Record aggregate evidence and leave the last slot paused. Historical replay requires separate coalescing approval.
