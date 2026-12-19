# Retain closed captures without transcription

Pipeline owns this one-time SCA-9909 operation under R-20261110-01. Release
owns production rollout. No STT, LLM, audio access, content reads, deletion,
status changes or recording relaxation. Keep SCA-9808 off. Go and missing
finish clocks remain separate (SCA-9678, SCA-6701).

## Order and stop conditions

1. Obtain independent review and merge through Release. Reconcile the generated
   manifest on **based-hardware / omi-uc1**. Require all three new ascending
   collection-group composites below READY there. Check the named database
   even if a default-database check passes. The emulator cannot prove readiness.
2. Deploy the guards to all Python recovery, quiet-task, sweep, metrics and
   repair runners. Verify actual 100% serving revisions and worker image digests,
   drain older consumers, use the same reviewed source for manual repair.
   Verify a fresh gauge timestamp and run readback before any writes.
3. Dry-run with a new private checkpoint. Compare eligible to the readback
   residual. Reconcile any drift with Pipeline including preexisting markers,
   unexpected post-cutoff markers, pending work, reader errors or changing
   traffic. Stop before apply on any discrepancy. Do not target a fixed quota.
4. After the operator handoff, apply with the verified count. Stop with Ctrl-C
   or at a page bound. An error or version mismatch pauses the run. Check
   serving, count drift and the checkpoint summary before resuming the same
   command. Never run parallel copies, replay an old checkpoint or remove a
   changed row's marker manually. Keep the private checkpoint through rollback.
5. Repeat readback and compare to the fresh served gauge. Report eligible,
   marked, skipped, changed, pending, residual, post-cutoff and all five stock
   values. Require zero pending, reconcile every residual and confirm no new
   post-cutoff marker. Near-zero closed over two hours supports the migration.
   All remaining overdue rows still count toward the parent target. Only then
   may Pipeline consider SCA-9808 separately.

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

Require `scan_complete=1`. Set `ELIGIBLE` to the reconciled dry-run integer,
not the historical estimate. Apply only as the designated production operator.

```bash
source ~/.local/bin/gcp-agent-env.sh prod-operator
export FIRESTORE_DATABASE_ID=omi-uc1
.venv/bin/python -m scripts.retain_closed_captures --checkpoint "$checkpoint" --apply --expected-eligible "${ELIGIBLE:?}" --pages 10000 --rate 50
.venv/bin/python -m scripts.retain_closed_captures --readback
```

Rollback is a separate decision. Stop apply, keep guards serving and recording
relaxation off. Use the original checkpoint and count. Rollback is one-way
for this checkpoint. It removes only its own timestamp from unchanged rows.

```bash
.venv/bin/python -m scripts.retain_closed_captures --checkpoint "$checkpoint" --rollback --expected-eligible "${ELIGIBLE:?}" --pages 10000 --rate 50
.venv/bin/python -m scripts.retain_closed_captures --readback
```

## Query plan and costs

The scan selects only status, closed flag, finish clock and marker from
`users/*/conversations/*`. It seeks by finish time and full document name on
the existing status, record_audio_closed, finished_at index. Only in_progress,
closed=true, timestamp finishes strictly before 2026-12-18T06:22:17Z with
the marker absent enter the plan. Each write rechecks the projected fields
and dry-run revision and commits with an update-time precondition. A lost
acknowledgement is reconciled by the pending paths and unique run timestamp.
Only one field is masked. The tool refuses writes if the privacy fence would
rotate a token. For N examined and E eligible rows, budget N projected reads
for discovery, E reads and at most E writes for apply, plus retries, query
charges and readback. Rollback adds one read and at most one write per tag.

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
