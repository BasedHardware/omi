# Held backlog units whose live target never persisted are placed by their own time

Contract: [batch-pipeline.md](../batch-pipeline.md#held-backlog-units-whose-live-target-never-persisted).

## Problem

A batch unit names the conversation that was open at capture time (`projection_binding.target_conversation_id`).
With `require_live_target` on, assignment refuses to create a row while that named row is absent
(`live_target_not_persisted`), because listen might still persist it and a new row would then be its twin. Backlog
units (not fresh, capture ended 6 h or more ago) are on the backfill lane, where that subtype strikes at once and the
unit is held as `quarantine_held`. Release requires the target to exist and be `completed`, so these holds never
release. After 7 days they are stamped `held_expired`, and the nightly redrive applies the same target check.

A read-only prod audit on 2026-12-13 counted about 68k held units with speech (252 h, 592 owners). About 97% of the
sampled targets do not exist and have no deletion tombstone: the live session was capped, or a desktop session never
persisted its row. About 535 new holds were written in the last day.

## What changes

All of it is behind `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED` (default off) and
`BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS` (comma-separated owner tags `sha256(uid)[:12]` or `*`; empty admits nobody).

- **Forward.** When assignment raises `live_target_not_persisted` for a non-record unit of an admitted owner whose
  capture ended at least `AWAITING_WRITER_AGE_SECONDS` (6 h) ago, the projector retries the assignment once without
  `_batch_require_live_target` and `_batch_redrive_target`. Assignment then takes its ordinary missing-target path.
  A target tombstone still supersedes inside the retry transaction, and a deletion that lands between the two
  attempts wins through the privacy fence. Anything else is placed by recorded time, as a unit with no live target
  is. Fresh captures, record-origin units and every other conflict keep today's behavior.
  (`utils/batch_pipeline/missing_target_placement.py`.)
- **Release.** `ProjectionReleaseStore.release` resets a held unit to `pending` (the existing reset:
  `projection_redriven_at`, attempt count, deadline and expiry cleared) when the owner is admitted, the unit is not
  record-origin, the capture is settled, its recorded projection policy requires the live target, any stored hold
  subtype is `live_target_not_persisted`, and the target doc and its tombstone are both absent. The next projection
  takes the forward path. For an admitted owner, an already `held_expired` row is no longer refused before this
  check by the restorable-cap early return, but it can only take this placement: no ghost settle and no ordinary
  release in that pass. Privacy refusals, binding and owner checks, `recovery_state`, operator intents, the
  three-release cap, `expected_job` / `expected_entry` and the `input_expiring` rules are unchanged.
- **Stored hold reason.** A held receipt now stores `hold_reason` (`conflict`, `poison_head`, `payload_contract`,
  `ambiguous_generation`) and, for an assignment conflict, `hold_conflict_subtype` (the bounded subtype token).
  A multipart summary names its first held part. `disposition` stays `ambiguous_generation`, so the release gate and
  the old-binary fence (`protocol_version: 2`, `lineage_quarantine_version: 1`) are unchanged. A release clears both
  fields with the held receipt.
- **Telemetry.** `omi_batch_pipeline_missing_target_placement_total{path=forward|release,outcome}` and an
  `event=batch_missing_target_placement path=... outcome=...` log line, with no owner, unit or target id.

## Which rows are visited

No new query. The automatic scan (`release_held_scan`, 128 rows a minute split between the result leg
`projection_state == quarantine_held` and the job leg `committed` + `recovery_state == held`) already pages through
expired rows, because expiry changes neither field. Before this change, those rows were refused by the
restorable-cap early return. The nightly redrive pages `held_expired` rows (32 a page, 5 s a tick, every 5 min) and
already reached `_target_restorable`. Both now reach the placement check for admitted owners.

## Pilot

The chief of staff sets the order and approves each step. Not before the deletion-coverage, duplicate-coverage,
scrap-grouping, quiet-recovery and run-id rules are in.

1. The QA account. Set the switch on and its tag in `_OWNERS` (tags only, never uids). Watch
   `path=release,outcome=released`, then `path=forward,outcome=placed`.
2. One owner, checked through the API by counts and times only.
3. About 20 accounts across cap-hold releases, pendant capture and desktop, then `*`. Watch
   `outcome=conflict|privacy|error` and the `omi_batch_held_expired_units` stock.
4. Complete this before the 59-day `input_expiring` mark (earliest about 2027-01-04 for November releases). After
   that mark only an operator release on the assignment leg can move a row.

Off stops both paths at the next unit. Units already reset to `pending` take today's fence and are held again.
