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
the collection-group status and event_type/status/name indexes, Typesense
write bindings, both schemas provisioned and zero keyword SDK retries.
Verify Pinecone is off across the fleet (`OMI_PINECONE_ENABLED=false`).
Leave serving settings alone. The job counts waiting vectors at launch and
excludes them from discovery and sibling reads. It checks up to 32 existing
processing vector leases once per launch for blocked wipes.
Existing vectors remain until separately purged. Verify
purge or rebuild before reactivation. This job refuses an enabled index because the
partition probes, filter deletes and transport retries have no verified
fixed charge. Pause other drains. Record the read budget and obtain any
required shared-budget clearance before running.

The only control is the server-only Firestore document
`memory_outbox_drain/backlog`. Restrict writes to operators and this job.
From `backend/`, create it only if missing. This command fails safely if it exists.

```sh
python -c 'from database._client import get_data_plane_firestore_client as client; client().document("memory_outbox_drain/backlog").create({"enabled": False})'
```

Never replace the document or clear counters. Verify the prices below against the provisioned region and contract
before enabling. Require fixed capacity, no incremental compute, network
or storage charges, and no separately billable retries. Otherwise hold.

| Operation | Reserved USD | Offline pricing basis |
| --- | ---: | --- |
| Firestore document read including empty query | 0.06 per 100,000 | [Firestore](https://cloud.google.com/firestore/pricing), UNVERIFIED multi-region ceiling, twice the regional example in batch-pipeline-shadow.md |
| Firestore write or delete | 0.18 per 100,000 | [Firestore](https://cloud.google.com/firestore/pricing), UNVERIFIED multi-region write rate also charged for deletes |
| Typesense delete or upsert | 1 per million | [Typesense](https://cloud.typesense.org/pricing), UNVERIFIED allowance above zero marginal requests on fixed capacity |
| Embedding and Pinecone | No calls allowed | [OpenAI](https://openai.com/api/pricing/) and [Pinecone](https://www.pinecone.io/pricing/), UNVERIFIED |

From `backend/`, use a dedicated shell and set only the control document's
boolean `enabled=true`. Each command requires separate authorization.

```sh
unset PINECONE_API_KEY
export CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED=1
python -m jobs.memory_delivery --preflight
python -m jobs.memory_delivery --first 10000
```

Use preflight’s waiting memory row count to estimate delivery cost. On 2026-12-28, 2,199,845 memory rows and 2,197,876 vector rows were waiting.

Preflight is read-only. It counts each known status and event type including
dead letters. Each count stops at 5,000,001 and that value means at least.
Investigate any difference between status totals and known types. Stop at
`waiting_limit` if pending, retryable and processing rows exceed five million.
One preflight costs at most 125,026 assumed reads. The job leaves 130,000
reads of headroom within the lifetime and daily budgets for that preflight,
operator readback, recovery and refused launches. Track these separately.
Do not loop on refusal or repeat preflight beyond this allowance.

Every launch checks waiting counts before delivery. The first 10,000 slots
rotate across eight disjoint document-name ranges. Check distinct accounts,
results by event, skipped and failed work, confirmed and uncertain operations,
elapsed milliseconds and nanodollars. These are totals across checkpoints.
A skip leaves work outstanding. `merge_marker` counts rows left waiting because a merge
wrote the mark on their source. A crash charges the outstanding page and
consumes its slots. Counts and time for those slots are incomplete. Keep
cursors and lease paths private. Hold on any uncertain, incomplete or
unrepresentative sample. Independently verify search presence and absence
on authorized fixtures, operation counts and billing.

Projection scales the observed mix and time to the projection share of
five million waiting rows. Read `projection.digest` on the control document.
Only after separate approval of this exact projection below budget copy
the digest to the string field `approved` and run

```sh
python -m jobs.memory_delivery --continue
```

Continuation starts at the beginning and advances by name. A completed pass
clears its cursor. A launch exceeding the projected allocation stops with
`projection_grew`. Each page prepays up to 32 rows, each with 129 reads,
12 writes and three requests, plus four reads and two writes per page.
Startup reserves three capped counts and a bounded processing-lease scan.
The gate includes confirmed, unknown and open reservations. The $15 and
10,000,000-read UTC daily limits reset together. The $60 lifetime limit
never resets. Projected cost at the limit refuses continuation even with
approval. No page starts in the last five minutes UTC. Investigate slow
RPCs, failed deliveries, more than 16 siblings, four evidence links,
clipped cleanup scans and exhausted row allowances before resuming.

**Stop and rollback.** Set `enabled=false` on the document immediately.
Disable subsequent invocations in the shell with

```sh
export CANONICAL_MEMORY_OUTBOX_DRAIN_ENABLED=0
```

Never relaunch while an earlier process may still be running.
An environment change does not affect an existing process. After an
interruption, wait five minutes and invoke the same delivery command with
both switches off. It releases its own expired lease before refusing work
with `disabled`. A release error leaves the cursor unchanged. Resolve the
error and repeat recovery. To resume after authorization, restore both
switches and repeat the interrupted command. An interrupted final sample
page seals on restart and still needs approval.
One admitted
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
