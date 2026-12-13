# Quarantine holds write only real changes; discovered follow-ups skip no-op attempts

BasedHardware/omi#27410, SCA-6905.

## Why

On 2026-12-04 (GMP ro-prod, 24 h), the periodic follow-up discovery scan closed 0.08% of its attempts:
66.0% coalesced and 27.6% incomplete. `ProjectionStore.hold_for_quarantine` was the largest single
Firestore writer (16.1M of 143M billed writes, 11.3%), and every one of its writes changed only
`projection_followup_due_at`, from one `now` to the next. Each incomplete attempt also ran the full
session check, privacy proof, accounting and hold transaction before learning that a sibling was not
ready.

## What changed

`BATCH_PIPELINE_PROJECTION_HOLD_UNCHANGED_SKIP_ENABLED` (default on): the hold no longer restamps an
already-ready row's follow-up due clock. It writes the row only when another field (state, finish clock,
backoff step) would change.
- A stamp at or before now is already due: the outbox and the scan read it as `max(now, due)`.
- A later stamp is a deferral, which the hold must not cancel.
- The restamp also used to defeat the follow-up due clock, because `defer_unchanged`'s preimage check
  always failed after the attempt's own hold rewrote the row.
- State moves and missing clocks are stamped as before. A repair of a ready row's finish clock or backoff step
  (including a sync-policy finish clock) keeps its follow-up stamp.
- The precheck takes the full path for any non-erased sibling without a job bound to the upload.

`BATCH_PIPELINE_FOLLOWUP_SIBLING_PRECHECK_ENABLED` (default on): a discovered page attempt on a ready
async row first calls `completion_cannot_progress`. It decides from sibling hints: this page's discovery
snapshots, plain reads for the rest, and one conversation read in the held record-seal case. If the
completion attempt would end incomplete and the hold would write nothing, the attempt returns
`incomplete` before the session check. Same-page siblings share one verdict per binding, cleared with the
page. Any binding mismatch, unready own receipt or other doubt takes the full path, which still verifies
every sibling transactionally. Only attempts started by periodic discovery use the precheck; targeted, requeued,
retried, owed and outbox attempts never do. The exit seeds no durable due-clock preimage, and while that clock is
active the precheck stands down so the full path defers the row from its validated transaction snapshot.

## Known window

The precheck decides on hints. A stale verdict can only skip an attempt that would have written nothing.
A sibling that becomes ready afterwards gets a targeted wake, and the scan's next visit checks again. A
run that would have ended `blocked` (for example, a revoked privacy generation) can now end `incomplete`.
Both are backoff outcomes with no retry series and no writes.

## Readback

- `omi_firestore_billed_writes_by_caller_total{caller="database.batch_pipeline_projection:hold_for_quarantine"}`
  falls by at least 90%, and `omi_batch_pipeline_projection_hold_field_changes_total{field="projection_followup_due_at"}`
  is near 0.
- The follow-up origin's billed reads fall, and the outcome `sibling_precheck_incomplete` is counted.
- The `completed` outcome count and `omi_batch_pipeline_text_to_closed_seconds` by source stay flat.

Rollback: set either switch to `false`.
