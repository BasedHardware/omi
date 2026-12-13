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

All of it is behind `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED` (default off),
`BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS` (comma-separated owner tags `sha256(uid)[:12]` or `*`; empty admits
nobody) and `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID` (the pilot run id; empty runs nothing).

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
- **Guard** (`utils/batch_pipeline/missing_target_placement_guard.py`). Before either path places a unit, bounded
  reads (`database/missing_target_placement_reads.py`) keep it held with a stored `placement_*` subtype and a counter
  outcome of the same name. The window is the job's `capture_at` + `duration_seconds`.
  - `deleted_nearby`: a tombstone of the owner whose `created_at` lies within 24 h before the capture ended and whose
    `deleted_at` is after the capture began, or is missing; an overlapping soft-deleted row; a full page (32); or a
    capture before 2026-10-10 (tombstones store `created_at` only since #21000). Tombstones and the purge match by id
    only, and store no end time. No code caps a live conversation: in a sample of 10,824 recent conversations, 29
    ran over 4 h (26 desktop), and the longest ran 18.6 h. None ran over 24 h.
  - `covered`: another conversation whose span overlaps the capture and holds content, from any source or device, or
    a full page (64). This is the sync live-overlap query shape (finished_at >=, started_at <=, created_at DESC),
    widened by 120 s.
  - `scrap`: a unit that would start a conversation with under 10 s of measured speech (about 25 words, the
    smart-merge floor). Speech counts this unit (the payload on the forward path, `held_speech_seconds` on release)
    plus the held units after it with the same missing target and gaps under `CONTINUE_GAP_SECONDS` (120 s, the
    recorded-time grouping). Units not yet projected count nothing. A unit joining a row of this run skips the rule.
  - `existing_row` / `user_edited` (inside the assignment transaction, `run_fence`): the plan may only create rows,
    or change rows of this run that carry no user edit (`user_title`, `starred`, `folder_user_set`,
    `sync_relevance_user_kept`, photos, `has_transcript_corrections`, `manual_speaker_assignments`, `title_locked`,
    non-private visibility, `smart_merge.role`, `external_data.merge_metadata`). Placement never appends into a
    conversation it did not create. Release does not recheck these two.
- **Grouping.** A release that admits a unit stamps `missing_target_placement_run` on its job and releases the held
  units chained after it, each with every fence except the scrap rule. Their projection under the same run skips
  the scrap rule, and they join the leader's row.
- **Quiet.** Created rows carry `recovery_run_id`, `processing_tier: historical` and
  `terminal_no_derived_effects`, and leave v3 intake (`recording`, `v3_pending`, `v3_pending_since` and the
  speech-landed stamp are taken back after `mark_new`). `process_conversation` stores historical rows without model,
  memory, task, app, folder, webhook or notification work (`historical_minimum.short_circuits`); opening one runs
  the summary-only path. Realtime webhooks already skip captures over 2 h old
  (`utils/batch_pipeline/realtime_webhooks.py`). The daily summary and the v2 recap drop rows with `recovery_run_id`.
  A placed row on an account's first 14 days can still take one of its first-three summary-ready push slots, but the
  historical tier never delivers a summary push.
- **Telemetry.** `omi_batch_pipeline_missing_target_placement_total{path=forward|release,outcome}` and an
  `event=batch_missing_target_placement path=... outcome=...` log line, with no owner, unit or target id.

## Which rows are visited

No new query. The automatic scan (`release_held_scan`, 128 rows a minute split between the result leg
`projection_state == quarantine_held` and the job leg `committed` + `recovery_state == held`) already pages through
expired rows, because expiry changes neither field. Before this change, those rows were refused by the
restorable-cap early return. The nightly redrive pages `held_expired` rows (32 a page, 5 s a tick, every 5 min) and
already reached `_target_restorable`. Both now reach the placement check for admitted owners.

The guard adds per decision: one tombstone query, one conversation query, one jobs query
(`state`, `owner_key`, `capture_at` range; existing index) and up to one result read per held chain member until
10 s is reached. A release that admits a unit also releases its chain, one transaction each.

## List and undo a run

Each pilot step sets a new `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID`. Placed units' result receipts name
their conversation, and every row a run created carries its id.

- List, per owner: `users/{uid}/conversations` where `recovery_run_id == <run>` (automatic single-field index).
  A fleet-wide `collection_group` listing needs a declared collection-group field index first.
- Undo, per row: skip any row that now carries a user-edit marker (above) and report it. Delete the rest without a
  tombstone, as the v3 rederive undo does (`database/conversations_v3_rederive.py`), because the user never deleted
  them. Their units stay `persisted`; a later batch reprojection is not triggered by the delete.
- Turning a run off: clear the run id or remove the owner tag. Units already admitted under it are rechecked in full.

## Pilot

The chief of staff sets the order and approves each step.

1. The QA account. Set the switch on, its tag in `_OWNERS` (tags only, never uids) and a run id. Watch
   `path=release,outcome=released`, then `path=forward,outcome=placed`, and each refusal outcome.
2. One owner, checked through the API by counts and times only.
3. About 20 accounts across cap-hold releases, pendant capture and desktop, then `*`. Watch
   `outcome=conflict|privacy|error` and the `omi_batch_held_expired_units` stock.
4. Complete this before the 59-day `input_expiring` mark (earliest about 2027-01-04 for November releases). After
   that mark only an operator release on the assignment leg can move a row.

Off stops both paths at the next unit. Units already reset to `pending` take today's fence and are held again.
