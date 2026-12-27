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

## Historical backlog operator (SCA-6637)

Keep disabled pending separate activation. Use one dedicated process from
`backend/` with the pinned data-plane client, a verified `omi-uc1` target,
the collection-group ascending status index, the existing Typesense write
bindings and both schemas already provisioned. Verify the deployed SDK has
zero retries for the keyword client. Require the existing Pinecone Exit
setting to be off for Pinecone RPCs (`OMI_PINECONE_ENABLED=false`).
Do not change a live deployment's setting to qualify. The operator leaves vector upserts
and deletes waiting, including superseded entries. The cumulative
`counts.vector_left` counts encounters, so another pass can count the
same row again. Existing vectors remain until separately purged. Verify
purge or rebuild before reactivation. This job refuses an enabled index because the
partition probes, filter deletes and transport retries have no verified
fixed charge. Pause other drains. Record the read budget and obtain any
required shared-budget clearance before running.

The only control is the server-only Firestore document
`memory_outbox_drain/backlog`. Restrict writes to operators and this job.
Initialize it once with boolean `enabled=false`. Never replace it or clear
counters. Verify the prices below against the provisioned region and contract
before enabling. Require fixed capacity, no incremental compute, network
or storage charges, and no separately billable retries. Otherwise hold.

| Operation | Reserved USD | Offline pricing basis |
| --- | ---: | --- |
| Firestore document read including empty query | 0.06 per 100,000 | [Firestore](https://cloud.google.com/firestore/pricing), UNVERIFIED multi-region ceiling, twice the regional example in batch-pipeline-shadow.md |
| Firestore write or delete | 0.18 per 100,000 | [Firestore](https://cloud.google.com/firestore/pricing), UNVERIFIED multi-region write rate also charged for deletes |
| Typesense delete or upsert | 1 per million | [Typesense](https://cloud.typesense.org/pricing), UNVERIFIED allowance above zero marginal requests on fixed capacity |
| Embedding and Pinecone | No calls allowed | [OpenAI](https://openai.com/api/pricing/) and [Pinecone](https://www.pinecone.io/pricing/), UNVERIFIED |

Set only `enabled=true` on the document. Use a dedicated shell. The backlog
command requires the shared drain switch to be exactly `1`, even though
the canary permits an unset switch. Do not set it fleet-wide.
The first command only counts waiting rows and its own reads. Each
subsequent command is a separate operator action.

```sh
export CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED=1
python -m jobs.memory_delivery --max-reads 1000
python -m jobs.memory_delivery --first 10000
```

Read aggregate `counts`, `confirmed`, `unknown`, `reserved`, `daily_reads`,
`daily_cost`, `total_cost` and `projection` from the document. Costs use
nanodollars. Keep the cursor private. Check failures, skips and unconfirmed
cleanup, compare a fresh dry sample and independently verify search presence
and deletion with authorized fixtures. The projection scales charged sample
operations to a planning ceiling of five million rows. Hold if this
ceiling does not cover the proposed pass. Compare confirmed operation
counts and unknown charges against independent billing before continuation. A crash charges the full outstanding page and
counts its slots against the sample. Resume with the same command after the
five-minute lease. If the sample ends on a crash, the next invocation seals
the projection. Require a representative sample before approving. At most
$60 projected, copy that exact reviewed `projection.digest` into the
document's string field `approved` before issuing

```sh
python -m jobs.memory_delivery --continue
```

Each pass follows document names, across accounts, through pending, retryable
and processing rows. A completed pass clears the cursor. Repeat for arrivals
behind the cursor and recovered leases. Each page prepays 32 rows or fewer,
129 reads, 12 writes and three requests per row plus four reads and two
writes per page. The gate includes confirmed, unknown and open reservations.
The $15 and 10,000,000-read UTC daily limits reset together. The $60 lifetime
limit never resets. No new page starts in the last five minutes UTC.
A denied launcher still needs a control read outside the page budget.
Reserve headroom for manual readback, denied launches and dry runs
within the shared daily allowance. Do not loop on refusal.
Stop and investigate slow RPCs (over two seconds), high failure or skip
counts, throttling, or an expired reservation. Failed deliveries back off
before exit. More than 16 siblings, four evidence links, clipped graph,
review or correction scans and exhausted row allowances require separate
review. A skip leaves work outstanding.

**Stop and rollback.** Set `enabled=false` on the document immediately.
Disable subsequent invocations in the shell with

```sh
export CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED=0
```

An environment change does not affect an existing process. One admitted
request can land after a switch or authority change. The job rechecks after
upsert and attempts deletion on changed authority while still authorized.
An interrupted or uncertain delivery retains a repair obligation. Wait for
lease expiry, verify provider absence independently and replay only under
fresh authority. Leave delivered rows and charges intact. Never restore
deleted content. Revert the job code if necessary. Delivered rows have
seven-day `expires_at` timestamps. The checked-in manifest declares no
`memory_outbox.expires_at` TTL policy. Verify live policy separately and
propose a reviewed registry and manifest change before relying on expiry.

A blocked, expired processing lease moves to retryable failure so account
purge can proceed. The repair obligation remains if the account returns.
No scheduler or alert is installed here.
