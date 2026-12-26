# Retain closed captures without transcription

Pipeline owns this one-time SCA-9909 operation under R-20261110-01. Release
owns production rollout. No STT, LLM, audio access, content reads, deletion,
status changes or recording relaxation. Keep SCA-9808 off. Go and missing
finish clocks remain separate (SCA-9678, SCA-6701).

**[Production writes disabled](../listen_pusher_pipeline/changes/2026-12-23-retention-writer.md).**
The CLI refuses apply and rollback, including
restarts, before opening a client or checkpoint. The [control](#writer-exclusion)
is offline only. No production initialization, access grant or rollout is approved.

## Order and stop conditions

1. Obtain independent review and merge through Release. Reconcile the generated
   manifest on **based-hardware / omi-uc1**. Require all three new ascending
   collection-group composites and the [marker index](#guard-rollback) READY
   there even if a default-database check passes. The emulator cannot prove
   readiness.
2. Deploy the guards to all Python recovery, quiet-task, sweep, metrics and
   repair runners. Verify actual 100% serving revisions and worker image digests,
   drain older consumers, use the same reviewed source for manual repair.
   Verify a fresh gauge timestamp and run readback before any writes.
3. Establish the [Python dispatch drain](#python-dispatch-drain) below.
   Dry-run with a new private checkpoint. Compare eligible to the readback
   residual. Reconcile any drift with Pipeline including preexisting markers,
   unexpected post-cutoff markers, pending work, reader errors or changing
   traffic. Stop before apply on any discrepancy. Do not target a fixed quota.
4. Stop until the trusted execution path below is approved and verified.
   A future executor must use the reconciled eligible count. Pause on any
   discrepancy, interrupt or error. Require a new grant before resuming.
   Never run parallel copies, replay an old checkpoint or remove a
   changed row's marker manually. Keep the private checkpoint through rollback.
5. Repeat readback and compare to the fresh served gauge. Report eligible,
   marked, skipped, changed, pending, residual, post-cutoff and all five stock
   values. Require zero pending, reconcile every residual and confirm no new
   post-cutoff marker. Near-zero closed over two hours supports the migration.
   All remaining overdue rows still count toward the parent target. Only then
   may Pipeline consider SCA-9808 separately.

## Python dispatch drain

**Stop before writes unless Release can maintain exclusion for the entire
operation.** A marker update conflicts with a transactional conversation
read. It cannot recall an issued GPU grant, a cached dispatch receipt or
a provider request. The workerd fence below covers a separate authority.

1. Obtain batch-custody approval for the reviewed commit. Release must show
   that the serving revisions or image digests include both sets of guards
   on backend, backend-sync, backend-sync-backfill, backend-integration,
   backend-listen, pusher, record-seal-worker and batch-pipeline-worker.
   Include scheduled seal repair, sweepers, manual redrives and every queue
   destination. Verify 100% traffic and no old pods, tasks or running jobs
   using older code. Resolve any other deployment gap with Release.
2. Pause new processing for the candidate set, including admission,
   promotion, seal repair, GPU pulls, provider and recovery dispatch,
   projection, summaries and cleanup. If isolation is unavailable, require
   a coordinated pause of those consumers or keep writes off. Preserve
   upload custody and durable queues. Turning off the token lease flag
   alone leaves promotion active.
3. Drain all in-flight work. Reconcile the exact candidates against original
   and recovery jobs, partial children, outstanding leases and grants,
   provider intents, retry queues, results and follow-ups. Require zero
   unresolved matches. Stop on any ambiguous vendor outcome, active work,
   unavailable evidence or count drift. A waiting-count sample cannot
   establish exclusion. Never delete a job or audio to clear this gate.
4. Maintain the pause through apply and readback, including each restart
   and any authorized rollback. Recheck exclusion and serving before
   resuming a writer. Resume guarded consumers only after reconciliation.
   Never roll back a guard while any marker remains. Keep SCA-9808 off.

## Guard rollback

Release must prove **zero markers across the entire conversations group**
before relying on an inverse that would remove either guard. All three stock
composites require `status` and miss statusless rows. The migration readback
also covers only a subset. Neither can establish this precondition.

1. Follow the [index workflow](../../../.github/agent-docs/firestore-queries-and-indexes.md)
   for cumulative reconciliation and source-pinned readiness. From a fresh
   read-only Release shell, verify the named database directly.

   ```bash
   source ~/.local/bin/gcp-agent-env.sh ro-prod
   gcloud firestore indexes fields describe retained_without_transcription_at \
     --collection-group=conversations --project=based-hardware --database=omi-uc1 --format=json
   ```

   Require the exact field resource under
   `projects/based-hardware/databases/omi-uc1/collectionGroups/conversations`.
   In `indexConfig.indexes` verify a unique `READY` single-field
   `COLLECTION_GROUP` entry ordering `retained_without_transcription_at`
   `ASCENDING`. Confirm all existing collection modes remain intact. A green
   default-database gate or pending build is insufficient.
2. Exclude **all** marker writers, including in-flight operations, retries and
   manual runs. Keep them excluded through the inverse and serving verification,
   and keep tagging disabled while any unguarded code can run. Immediately
   before relying on the inverse, recheck exclusion and READY, then send this
   fresh read-only POST to
   `https://firestore.googleapis.com/v1/projects/based-hardware/databases/omi-uc1/documents:runAggregationQuery`.
   Use no status, clock, value or path filters, limits or stale read time.
   Never fetch documents.

```json
{
  "structuredAggregationQuery": {
    "structuredQuery": {
      "from": [{"collectionId": "conversations", "allDescendants": true}],
      "orderBy": [{"field": {"fieldPath": "retained_without_transcription_at"}, "direction": "ASCENDING"}]
    },
    "aggregations": [{"alias": "markers", "count": {}}]
  }
}
```

The [ordering](https://firebase.google.com/docs/firestore/query-data/aggregation-queries)
counts field presence, including explicit null and missing status.
Require a complete successful response with a fresh `readTime` and exactly
one result with `aggregateFields.markers.integerValue` equal to `"0"`. Record
the source SHA, target, READY, writer exclusion, count and UTC read time.
Repeat the checks and count immediately before executing any inverse.
**Stop** on a positive
count, missing or ambiguous evidence, an error (including HTTP 400), loss
of exclusion or any drift. Keep both guards serving and the inverse disabled.
Zero alone grants no rollout approval. If rolling back this index change,
leave the additive index in place and keep the inverse disabled.

Budget one extra index entry per marked timestamp and none for an absent
field. At 410k markers, a 102-byte document name yields about 75 MiB
(192 bytes per [entry](https://firebase.google.com/docs/firestore/storage-size)).
Budget about 410 [billed reads](https://firebase.google.com/docs/firestore/pricing#aggregation_queries)
per full count at that size, one at zero. This is an operator check only.

## Writer exclusion

The offline implementation in `scripts/retention_control.py` accepts only
loopback Firestore demo clients. It uses one content-free document at
`batch_pipeline_prod_maintenance/retention_sca9909`. No paths, user data,
checkpoints or credentials go in it. Only the private SQLite plan stores
candidate paths. Neither a dry run nor readback touches the control.

### Required authority before production

- Release must own the only controller that can initialize, hold, grant
  or authorize recovery. Require an isolated executor pinned to the reviewed
  source with private durable checkpoints. Bind checkpoint, direction, count
  and limits inside that process. A requester may submit only a one-use
  epoch for a bound run and receive counts. No shell, arbitrary payloads,
  Firestore credentials, checkpoint access, impersonation, deployment or
  arbitrary job overrides for requesters. No production transport exists here.
- Scope any future dedicated identity to `based-hardware / omi-uc1`.
  Bootstrap needs `datastore.entities.create` for one create-only record.
  The trusted process needs `datastore.entities.get` for point reads and
  `datastore.entities.update` for conditional control and marker writes,
  plus the existing authorized workerd privacy channel. No document delete,
  jobs database or index administration. Keep scan and counts under the
  existing read-only path. Validate effective permissions and denials before
  use. [Firestore IAM](https://firebase.google.com/docs/firestore/security/iam)
  does not express these specific transition checks. The trusted process
  must enforce them. A project-wide datastore user can bypass this protocol.
  [Server clients bypass client rules](https://firebase.google.com/docs/firestore/security/get-started).
- Require evidence excluding older scripts and existing processes, copied
  binaries, direct REST and Admin SDK mutations, manual and scheduled retries,
  V3 raw restores and full-document imports or proof of disjoint scope.
  Account for active access grants and all requests already sent. Respect
  erasure and stop on drift. A deploy lock or a local file lock is insufficient.
  Require zero unresolved operations through serving verification and readback.
- Rollback of an approved access change must first stop new requests, hold,
  reconcile, remove the dedicated execution and grant permissions, and verify
  denial. Leave the record held and both guards and indexes in place. Never
  restore the unfenced script as a fallback. No access change is part of this PR.

### Offline protocol and recovery

1. Initialize held once. Missing or invalid state stops the operation. Release
   arms against the exact observed held version. The executor must consume
   that epoch once with the bound checkpoint UUID and direction. There is
   no expiry, automatic takeover or ability to adopt a newer version.
2. Persist the pending page in SQLite. Conditionally record its opaque ID
   before privacy requests. Include the control transition to committed in the
   [same atomic batch](https://firebase.google.com/docs/firestore/manage-data/transactions)
   as all marker updates. Chain returned update times through each page and
   close. Only a clean close after privacy and SQLite acknowledgements returns
   the record to held.
3. A hold changes the version and verifies the returned revision with a fresh
   read. If the hold wins, the entire delayed page fails without changing
   conversation state. If the page wins, a stale hold fails. On missing reply
   or conflict, stop and establish a fresh hold. A stopped executor remains
   unresolved even after repeated holds. No timeout proves drain.
4. Before recovery require all prior processes and outstanding privacy calls
   accounted for. Release can rearm a stopped operation only for the original
   checkpoint and direction. A pending committed page requires the exact
   control commit revision on every row and the expected marker postimage.
   Retry outstanding undo acknowledgements. A pending uncommitted page
   requires every original preimage and repeats the privacy checks. Missing
   evidence, drift or unknown workerd outcomes keep the operation stopped.
   Preserve the private checkpoint. Never copy or recreate it to resume.
5. Record only counts and times. Require held, zero active or unknown requests,
   zero pending rows and uninterrupted exclusion. Follow [guard rollback](#guard-rollback)
   for a fresh unfiltered zero under exclusion and again immediately before
   any inverse. Hold through serving and readback.

## Required writer coordination

Keep the operation off until Release has the schema and writer approval
for migration `018_record_retention.sql`. Confirm all serving workerd
revisions use that migration and the coordinated privacy endpoint. Drain
older workers and writers. Exclude any cohort with existing unseeded
sessions, pre-existing markers or another marker writer until reconciled.
The native ramp, pins, tag writes and SCA-9808 stay off.

Apply and rollback require the existing authorized Python privacy caller,
its existing `GO_BATCH_WORKERD_URL` and `GO_BATCH_WORKERD_AUDIENCE`, and
the trusted executor above. A local operator login alone does not grant this
identity. Stop if that environment is unavailable. Never provision a jobs
database credential or change IAM for the script. Dry-run and readback
do not require the writer.

The authorized privacy caller sends the checkpoint timestamp, path components and document
version to `POST /internal/batch/privacy/record-retention`. A block must
return 204 for every row before the Firestore page can commit. A grant
with an unknown outcome keeps the block in place even after lease expiry.
Pause on any refusal. Resume the same apply checkpoint to reconcile a lost
acknowledgement before requesting rollback. Do not override a block after
drift or an ambiguous dispatch. Keep the affected recording excluded and
reconcile provider receipts and the exact document version with Pipeline.

Rollback first checks ownership of the block, then removes the exact
marker with a version precondition. The worker verifies the later unmarked
version before reopening. Retry the same rollback after a lost response.
Go retains any unacknowledged summary through upload handback and wakes
it from SQL on removal. Keep the worker and fence running during rollback.

## Operator commands

From `backend/` in the reviewed checkout, in a dedicated operator shell.
Use a private durable directory outside Git. The local SQLite checkpoint
contains document paths, timestamps and progress. Never publish it. Output
is counts only. Use the same path across invocations. The example page bound
covers 500,000 documents. Default is ten pages. Rate is rows/s in batches of
50, with a maximum of 200. Timeouts or interrupt leave committed pages safe.

```bash
source ~/.local/bin/gcp-agent-env.sh ro-prod
export FIRESTORE_DATABASE_ID=omi-uc1
gcloud firestore indexes composite list --project=based-hardware --database=omi-uc1 --filter='name:collectionGroups/conversations/'
umask 077
mkdir -m 700 "$HOME/sca-9909"
checkpoint="$HOME/sca-9909/run.sqlite"
.venv/bin/python -m scripts.retain_closed_captures --readback
.venv/bin/python -m scripts.retain_closed_captures --checkpoint "$checkpoint" --pages 10000 --rate 200
```

Require `scan_complete=1` and reconcile counts. Stop here. Any future
rollback requires separate approval, the original checkpoint and the
original count. Rollback is one-way for that checkpoint.

## Query plan and costs

The scan selects only status, closed flag, finish clock and marker from
`users/*/conversations/*`. It seeks by finish time and full document name on
the existing status, record_audio_closed, finished_at index. Only in_progress,
closed=true, timestamp finishes strictly before 2026-12-18T06:22:17Z with
the marker absent enter the plan. Each write rechecks the projected fields
and dry-run revision and commits with an update-time precondition. A lost
acknowledgement requires the pending paths, last page receipt in the control,
exact commit version and expected marker postimage. Budget two control writes
per page (16,396 for 409,891 rows) plus initialization, grant, claim, hold,
close and retry transitions. Only one conversation field is masked. The tool refuses writes if the privacy fence would
rotate a token. For N examined and E eligible rows, budget N projected reads
for discovery, E reads and at most E writes for apply, plus retries, query
charges and readback. Rollback adds one operator read and at most one write per tag.
Workerd adds no Firestore reads on block or ownership check. Each undo
verification adds two reads (deletion and conversation) and no writes.
Recovery repeats the page read and any unconfirmed verification. Report
those separately from the two reads to seed a new native recording.

The stock sampler uses one read-only transaction. For each query, order by
the marker last to count field presence M (including explicit null). Reject
M above 500,000. Count at most M + 10,001 total in the same range and subtract
exact M. This gives min(unmarked, 10,001), even if the oldest row lacks the
field. No cutoff is used by the gauge. The over-one-hour bucket adds the
disjoint one-to-two-hour band to over-two-hours and caps the result. Only
all/all includes missing clocks.

New conversations collection-group index prefixes, each ending in
`retained_without_transcription_at ASC, __name__ ASC`, are `status`,
`status, finished_at` and `status, record_audio_closed, finished_at`.
Each tick uses ten count aggregations, no document downloads. Each marked
entry contributes to at most three ranges. With 410k markers, the paired
aggregates match at most 2,510,005 entries per tick (about 2,520 billed reads
including rounding). At the 500k global bound budget 3,060 reads per tick.
Confirm scan and billable counts with Query Explain after index creation.
See [Firestore aggregation semantics and pricing](https://firebase.google.com/docs/firestore/query-data/aggregation-queries).
