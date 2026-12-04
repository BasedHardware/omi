# Provider STT eligibility-to-start sample

Use this read-only sample after the attempt-evidence writer and its Firestore
index are serving, then let a fresh UTC window elapse. Release owns index and
TTL rollout, writer deployment, and routing decisions. The sample reads only
the time-addressable attempt-evidence collection, emits aggregates, and never
prints row IDs, attempt tokens, or transcript data.

## Release rollout

The evidence writer adds one content-free record in the same pending-to-running
transaction as each provider attempt start. Before deploying that writer:

1. Apply the `batch_pipeline_{prod,dev}_provider_attempt_evidence` composite
   indexes from the checked-in `firestore.indexes.json` through the standard
   Firestore index release path. Wait until the target stage's index is
   `READY`.
2. Preview and apply the 30-day TTL policy in the target Firestore project. Run
   from `backend/` with the target stage's project explicitly selected:

   ```bash
   python -m scripts.batch_pipeline_ttl \
     --project <firestore-project> \
     --policy deploy/batch-pipeline/provider-attempt-retention.json
   python -m scripts.batch_pipeline_ttl \
     --project <firestore-project> \
     --policy deploy/batch-pipeline/provider-attempt-retention.json \
     --apply
   ```

   Confirm the target collection group's `expires_at` TTL state is `ACTIVE`.
   TTL deletes are billed separately from document writes and reads.
3. Deploy the writer through the normal Release path. Confirm the deployed
   revision is serving and a new evidence row is being written before starting
   the first gate window. Do not use a window from before both the writer and
   index were serving.

Rollback is owned by Release. Stop using this sampler and revert the additive
writer if the rollout must be rolled back. The evidence collection is
independent of jobs and contains no user content. Leaving its additive index
and TTL policy in place is safe while the writer is reverted; remove them only
through a separately reviewed schema change after confirming no deployed
writer still uses them.

## Run the sample

Run from `backend/` with read-only credentials scoped to the intended Firestore
project. Use `ro-prod` for production and a fresh, completed UTC window:

```bash
python -m scripts.batch_provider_stt_wait_sample \
  --project <firestore-project> \
  --stage prod \
  --since <fresh-start-utc> \
  --until <fresh-end-utc> \
  --page-size 500 \
  --max-pages 100
```

`--since` is inclusive and `--until` is exclusive. The collection query filters
on stage and `started_at`, so it includes attempts regardless of the job's
current route or intent. Each page is limited to 500 documents and there are at
most 100 result pages. A final one-document lookahead distinguishes an exact
cap from a truncated window. The result cap is 50,000 documents and the
document-read cap including lookahead is 50,001. The sampler stops and reports
`truncated_passes: 1` if the lookahead finds another row. A truncated sample
cannot clear the gate; narrow the UTC window and report the separate windows.

Document reads and index-entry reads are separate billing dimensions. This
query has equality on `stage` and a single range field, `started_at` (both time
bounds use that same field, and it is also the only explicit order field).
Firestore Standard does not bill index-entry reads for queries with at most one
range field ([pricing](https://firebase.google.com/docs/firestore/pricing)). Keep
`__name__` out of the query's filters and explicit ordering; adding another
range field changes that cost. The lookahead is one additional document-read
allowance and does not change the query's range-field shape. Each attempt adds
one document write in the existing start transaction; its `expires_at` causes
one separately billed TTL delete after 30 days. The composite and automatic
indexes add storage overhead; Firestore Standard does not separately bill index
entry writes ([Standard edition](https://firebase.google.com/docs/firestore/standard-edition)).
The planning budget allows up to three sample windows per day, or 150,003
document reads total. Account for each lookahead within its window cap; more
than three windows per day or a larger per-window cap requires a reviewed
budget update.

The aggregate output reports the UTC window, evidence rows scanned, configured
result and document-read caps, lookahead rows returned, deduplicated attempt
count, paired and missing counts, trusted-pair coverage, nearest-rank p95 wait,
oldest paired wait, truncation, and counts by timestamp provenance. Attempts
are keyed by a stable private hash of job and attempt identity; IDs and tokens
are used only internally for deduplication and never leave the process.

Eligibility values from the attempt record are paired only with that same
attempt's `started_at`. Historical attempts without a persisted eligibility
time remain missing and are never backfilled. Legacy
`eligibility_observed` stamps are counted as untrusted missing data and
excluded from p95 because they record provider start, not the eligibility
boundary. The record captures no job route, current intent, transcript, audio,
or provider payload.

Provenance values identify the existing writer boundary: `provider_admission`
for fresh admission, `vendor_held_redrive` for a released vendor hold, and
`eligibility_deferred_until` for the scheduled earliest recheck after funding
or policy deferral. Retries and vendor failover create distinct attempt
evidence records while retaining the eligibility boundary for the same active
period. A new parked eligibility period is paired only with its own attempt.

The 15-minute gate requires a fresh, untruncated window with at least one
verified pair and p95 below 900 seconds. Zero verified pairs or truncation is
not a pass. An untruncated p95 at or above 900 seconds is a valid measurement
and fails the ramp gate. Report the aggregate result and reproducible command
on SCA-5183 and SCA-6375. Release decides any routing change.

Do not use the ordered-merge backlog release clock for this metric: that
release acts on rows after transcription and cannot establish a pre-start
eligibility boundary.
