# Batch identity evidence spends less of its budget re-checking units (SCA-8833)

## What changed

- `utils/conversations/batch_identity_evidence.py` no longer checks every decoded unit inline, one at a time. A
  unit is checked inline only when its audio is about to be sent for a new embedding. Units served from the
  embedding cache, or without eligible labels, send nothing, so they skip that serial check.
- `load` no longer runs a full revalidation pass at its end. Grouping is in-process, so the caller's pass after
  grouping is what guards the cache upload. The pass after the upload runs only when there was an upload; without
  one, the pass after grouping is already the last thing before publication.
- Every decoded unit is still checked in parallel before the cache upload and again before publication.
  `REVALIDATION_PASSES` drops from 3 to 2. The cost of one check is seeded from the measured per-unit reference
  read, which is the same transaction, until an inline check is measured.
- `resolver_exit` gains `revalidation_wait_s`, the longest wait on the shared revalidation executor in each pass,
  summed. It separates a saturated executor from slow reads.

## Why

ro-prod, 2026-12-13 01:45–03:45Z, backend-sync `backend-sync-7f9a9ea-48960348529-1` (carries #28030):

- 183 `batch_identity_evidence outcome=unavailable exception_type=ArtifactReadLimit` lines filled 24 of 24
  five-minute buckets.
- 208 of 612 first-pass `resolver_exit` rows ended `unavailable` with `stop_stage=revalidation_s`. Their stage
  times sum to the whole 45 s budget (p50 44.7 s). That breaks down as reference reads p50 10.1 s, decode 15.9 s,
  embedding 0.8 s and revalidation 13.8 s (p90 22.2 s), on p50 61 / p90 157 speaker scopes. Resolved exits spent
  revalidation p50 1.3 s.
- The serial inline check is the same reference transaction as the reference read, so it costs about as much as
  the 10 s reference pass. The validator closures already use the full conversation deadline, so widening
  `budget.deadline` would not have changed them.

## Rollout

No flag. Privacy, erasure, ownership and source-fence checks still run on every unit before anything leaves the
invocation: before the cache upload and before publication. They also still run on each unit before its audio is
sent for a new embedding. The done check is the query above filling fewer than 11 of 12 five-minute buckets over
a serving hour on the revision carrying this change.
