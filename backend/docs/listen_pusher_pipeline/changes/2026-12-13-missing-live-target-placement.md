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
  record-origin, the capture is settled, its recorded projection policy requires the live target, its stored hold
  reason is `conflict` with subtype `live_target_not_persisted` or a rechecked `placement_*` refusal, and the target
  doc and its tombstone are both absent (`missing_target_placement.releasable_hold`, `target_placeable`). The next
  projection takes the forward path. The release module does not import the placement module: the projector's scan
  and the nightly redrive pass it in (`ProjectionReleaseStore(placement=...)`); without it nothing is placed. For an
  admitted owner, an already `held_expired` row is no longer refused before this check by the restorable-cap early
  return, but it can only take this placement: no ghost settle, no ordinary release and no ghost count for a privacy
  refusal in that pass. Privacy refusals, binding and owner checks, `recovery_state`, operator intents, the
  three-release cap, `expected_job` / `expected_entry` and the `input_expiring` rules are unchanged.
  - A hold written before reasons were stored (neither field) qualifies only on positive evidence: assignment
    conflicts are held per part, so its receipt names a part (`part_index`). A poison head held on its first failure
    (`_hold_failing_head`) and a payload-contract hold before any part write a unit receipt with no `part_index`, so
    they stay held. So does a hold whose chain head waited on something other than an assignment conflict:
    `projection_blocked_since` set with a `projection_block_type` other than `SyncAssignmentConflict`, a poison head
    held after a transient error whose release would restart its 24 h retry window in front of the owner's later
    units. A live-target hold whose head waited while the capture was fresh carries the conflict stamp and still
    qualifies, on a part receipt or on the unit receipt `_hold_failing_head` wrote when a fresh capture's writer wait
    ran out its 24 h bound (about 0.8% of held units with speech in a prod sample). A pre-reason payload-contract or
    `ambiguous_generation` hold written inside a part, or a poison head that first waited on the conflict, is taken
    back at most once, since its next hold stores its reason.
  - `poison_head`, `payload_contract` and `ambiguous_generation` holds, other conflict subtypes and parked heads
    (`projection_park_reason`, which store no hold reason) never qualify.
  - Every held receipt must qualify, the summary and each held part, because a multipart summary names only its first
    held part.
  - A refusal found here is counted once, after the commit (`path=release`), and noted on the result row
    (`placement_refusal`); a refusal the forward path stored or a pass already noted is not counted again, and a
    release clears the note. Retried transactions count nothing twice. The note keeps the latest refusal only, so a
    unit whose refusal changes and comes back (near existing, then deleted nearby, then near existing) counts the returning one
    again.
- **Stored hold reason.** A held receipt now stores `hold_reason` (`conflict`, `poison_head`, `payload_contract`,
  `ambiguous_generation`) and, for an assignment conflict, `hold_conflict_subtype` (the bounded subtype token). A
  multipart summary names its first held part; release checks every held part. A chain head whose assignment conflict
  ran out its retry bound (`_hold_failing_head`, a fresh capture's writer wait) stores `conflict` and the conflict's
  subtype, not `poison_head` (`projection_disposition.head_hold`). As on main, `record_conflict_hold` does not count
  these head-path conflict holds; only the assignment seam's holds (`hold_conflict`) are counted. `disposition` stays
  `ambiguous_generation`, so the release gate and the old-binary fence (`protocol_version: 2`,
  `lineage_quarantine_version: 1`) are unchanged. A release clears both fields with the held receipt.
- **Guard** (`utils/batch_pipeline/missing_target_placement_guard.py`). One decision says whether a unit lands. The
  forward path and release ask it about the unit, and the forward path asks it about every neighbour whose words it
  counts, so a counted unit is one the write accepts. `survey` reads what surrounds the unit once
  (`database/missing_target_placement_reads.py`, 18 min either side); `Survey.refusal` judges any unit in it;
  `chain_refusal` adds up the words. Only clean chains are placed. Everything else stays held, as today, with a
  stored `placement_*` subtype and a counter outcome of the same name.
  - `deleted_nearby`: a tombstone (`deleted_conversations.created_at`) or soft-deleted conversation of the owner
    created within 12 h either side of the unit (the chief of staff's bound) or touching its audio, a full page of 32
    tombstones, or a capture before 2026-10-10 03:03:09Z. Tombstones store `created_at` only since #21000, first
    deployed to production at 2026-10-09 15:03:09Z (`gcp_backend` run 37929369543); 12 h later every conversation
    of a capture's window was created, so deleted, after that deploy. In a sample of 10,824 recent conversations, 4
    ran over 12 h (all desktop), the longest 18.6 h.
    - One exception: a soft-deleted row this run created and this run's own merge absorbed (`sync_merged_into`),
      when the row it went into is this run's too and still live. Every other deletion counts: the user's, also of
      the absorbing row; smart-merge donors; record merges; ordinary sync merges.
  - `near_existing`: any other conversation of the owner lies within `CONTINUE_GAP_SECONDS` (120 s) of the unit's
    audio, from any source or device, with or without content. Only a row this run is building from the same capture
    (source, device and lock state) and that no user has edited does not count.
  - `unclear`: an untrusted capture clock; more than 120 s of audio, so it could project as several parts; a unit of
    another source, device or lock state within 120 s; or more than 1 s of audio in common with another unit (the
    same audio held twice, where both stay held).
  - `scrap`: the unit's conversation would stay under `MIN_HOME_WORDS` (150, `utils/conversations/v3/word_floor.py`),
    the minimum live capture needs before a finished automatic conversation is listed on Home with a summary
    (`utils/conversations/v3/visibility.py`, `below_word_minimum`). Its chain is the owner's clean units, whatever
    missing target each names, linked by gaps under 120 s between the spans assignment writes: the capture's start to
    its last word. Some run of them that holds this unit and whose starts lie within 10 min must hold 150 words.
    Every unit of that run finds the same run, so the order of release does not matter.
    - Words are `text_word_count` over the segments sync admission leaves (`projection_segments.admitted_segments`,
      the calls `build_incoming` makes). Each neighbour's transcript is read once, nearest first, until 150.
    - A neighbour counts only if it will land: not record-origin, capture settled, its own policy requires the live
      target, that target absent and not deleted, on the same side of every End, and either still pending, held
      for a stored reason release takes back with a release left, or already in a row of this run the chain can join.
    - Release reads no transcript. It takes a scrap back only when a clean unit beside it is in a row of this run.
  - `window_full`: more than 256 units, 256 conversations or 1,024 conversations by `created_at` around the unit.
  - `would_change_existing` (inside the assignment transaction, `run_fence`): the plan may only create a conversation
    or extend this run's rows that carry no user edit (`user_title`, `starred`, `folder_user_set`,
    `sync_relevance_user_kept`, photos, `has_transcript_corrections`, `manual_speaker_assignments`, `title_locked`,
    non-private visibility, `smart_merge.role`, `external_data.merge_metadata`). The survey holds such units first;
    the fence catches a change that lands between the survey and the write. Release does not recheck it.
- **Grouping.** Release takes back one unit per transaction, each with its own checks; the held scan reaches a
  chain's other units on its own pages. Released units skip the predecessor check, so they may project in any order.
  Assignment never absorbs a row that already has its title, so how many cards a chain becomes depends on when titles
  arrive: each has 150 words or more, and a piece landing between two titled cards joins one of them.
- **Home.** Assignment keeps a placed row `home_hidden` with reason `below_word_minimum` (the v3 reason, so v3
  outline context skips it too) while its transcript is under 150 words, and lists it again once a join brings it
  to 150 (`assignment_policy.gate_placed_home`, every assignment write to the row, placed or ordinary speech). The
  stored `home_list_visible` bit follows. A row whose chain lands out of order, or that a held unit never reaches, is
  never listed under the minimum. Home's date drill-in still shows it, as it shows v3's short rows.
- **Quiet: one mark.** Created rows carry `processing_tier: historical`, plus `recovery_run_id` and
  `terminal_no_derived_effects`, and leave v3 intake (`recording`, `v3_pending`, `v3_pending_since` and the
  speech-landed stamp are taken back after `mark_new`). The historical tier is the mark every consumer checks:
  - `process_conversation` stores the model-free minimum for automatic triggers (`historical_minimum.short_circuits`
    and the idle policy), so no tasks, memories, apps, folders or notifications run;
  - `relevance_content.exclude_from_derived` refuses it for every consumer except notes: action items, memories
    (legacy and v3 extraction), the daily summary mail and its recap inputs;
  - the v2 daily recap, the summary-ready push (`conversation_historical`), exports
    (`trigger_external_integrations`), the conversation-created webhook, batch realtime webhooks
    (`skipped_historical`) and v3 conversation-created delivery (`created_eligible`) skip it; v3 automatic
    summaries already did (`summary_eligible`).
  - Ordinary speech that later joins a placed row keeps it quiet: the tier, `terminal_no_derived_effects`, the
    idle marker and `summary_blocked_reason` stay (`assignment_policy.apply_idle_contribution`).
  - An ordinary plan never absorbs a placed row as a donor (`assignment_policy.placed_donors`): assignment replans
    without it, so its quiet speech never moves into a row without the mark.
- **Title and summary.** Every created row gets the idle backlog's `title_emoji` marker (`config/batch_idle_backlog.py`)
  with `projected_at`, `overview: true` and the run id. The marker dates the row from its projection for the 72 h
  enrichment age gate, so the row is not parked, and buys an automatic title call
  (`historical_minimum.apply_idle_minimum`, `minimal_redrive.generate_title`) over the deterministic stand-in title.
  That call already returns an overview; `overview: true` keeps it as the summary. No structure generation or smart
  merge runs, and nothing in the list above fires. v3 intake (`triggers.mark_new`) clears `structured` before placement,
  so placement puts the stand-in back; without it the claim (`conversation_idle_policy.idle_processing_policy`) never
  grants the call.
  - Why `title_emoji` needed a change: it drops the overview, and its open-time summary is refused (409
    `idle_backlog`), so rows would carry a title and no summary. `title_emoji_full_on_open` runs the full pipeline
    (tasks, memories) on first open. The `overview` flag is the only addition.
  - One title over the whole chain: while the row is under the Home gate (`home_hidden_reason ==
    below_word_minimum`) an `overview` marker claims no call, since a title then would describe the first piece
    only and replacing the stand-in ends every later claim. The join that lifts the gate claims it.
  - Retries: an `overview` marker may claim up to 3 calls (`idle_backlog.title_attempts`), one per automatic trigger
    while the stand-in title is still there. A failed call (`path=title,outcome=failed`, logged with the run id) or
    a write a later join fenced out leaves the stand-in, so the row's next automatic trigger (a join, a recovery
    pass) retries. After 3 the row keeps its stand-in title. Other idle markers keep their one-shot claim.
  - A piece of 150 words or more that lands first is titled at once, and pieces that join later are not in its
    title. Titles are not redone: an `overview` claim stores the end of the speech it covered
    (`idle_backlog.title_claimed_through`, the row's `finished_at`, with `title_claimed_at`), and the listing flags
    such a row as `titled_early` for the chief of staff.
  - The processing hold's `unchanged`, `late_cap` and `immaterial` outcomes (`utils/enrichment/callback.py`) settle
    the hold and claim no title. The row keeps its stand-in title and the listing names it `untitled`.
  - A single-piece row whose call failed has no later trigger. After each step run
    `scripts/missing_target_placement_rows.py --uid <uid> --run <run>`. It counts the run's rows as `titled`,
    `titled_early`, `waiting` (under the Home gate) or `untitled`, and prints the ids of every row but `titled`,
    never text. `--retitle` takes the operator title claim for each `untitled` row
    (`conversation_idle_policy.claim_operator_title`: stand-in title only, never under the Home gate, not within 10
    min of the last claim, and it spends every automatic attempt, so no automatic call races it) and titles it
    through minimal redrive's operator path (`title_new_conversation`: title and overview, fenced on the row's sync
    revision). `--drained`, once the step has drained, exits 1 while any row is `waiting`: nothing more lands, so
    those rows are failures to undo (below). No short cards.
- **Telemetry.** `omi_batch_pipeline_missing_target_placement_total{path=forward|release|title,outcome}` and an
  `event=batch_missing_target_placement path=... outcome=...` log line, with no owner, unit or target id (the title
  failure line names the run id).

## Which rows are visited

No new query. The automatic scan (`release_held_scan`, 128 rows a minute split between the result leg
`projection_state == quarantine_held` and the job leg `committed` + `recovery_state == held`) already pages through
expired rows, because expiry changes neither field. Before this change, those rows were refused by the
restorable-cap early return. The nightly redrive pages `held_expired` rows (32 a page, 5 s a tick, every 5 min) and
already reached `_target_restorable`. Both now reach the placement check for admitted owners.

The guard adds per decision one jobs query (`state`, `owner_key`, `capture_at` 18 min either side, 256 rows; existing
index), one conversation query by `created_at` (1,024 rows), one by span (256 rows) and one tombstone query (32 rows),
plus a read by id for a merged row whose survivor lies outside those pages. The forward path also reads each counted
neighbour once (job, receipt, target, tombstone and stored result) until 150 words are counted. Release reads none.

Coverage admission (`batch_coverage.admit_projection`) runs after `build_incoming`, so a member's count does not
see what it would drop from that member. Production is unaffected today:
`CAPTURE_COVERAGE_MODE` is unset there (shadow) with no serving cohort, and shadow drops nothing. Recheck before
serving it for an admitted owner.

Placement answers from what it read just before the assignment transaction. Three things can still leave a row short,
each only while a chain is half landed: the user deletes or edits something near it, another conversation or unit
lands beside it, or a piece fails for another reason (a privacy refusal, an unreadable result). The remaining pieces
then stay held, the row stays off Home, and `--drained` names it. A deletion between the read and the commit is missed
for that one piece, unless it is the unit's own target (its tombstone is read inside the transaction) or the privacy
fence catches it.

## What lands, what stays held

Replayed on the real layout of the pilot's pieces (10,258 pieces, 25 owners; times, lengths, targets and word counts
only, shifted dates and made-up words) through the real projector, assignment and release:

| Rule | Titles | Pieces placed | Cards | Cards under 150 words |
|---|---|---|---|---|
| Judged by two rules, the count and the write | late / at once | 1,243 / 2,033 | 360 / 448 | 93 / 108 |
| A wider rule, not built | late / at once | 7,652 / 7,652 | 177 / 539 | 0 / 0 |
| **This rule**, only this run's own merges ignored | late / at once | 8,851 / 8,851 | 249 / 688 | 0 / 0 |
| This rule, every merged row ignored (not built) | late / at once | 8,851 / 8,851 | 249 / 688 | 0 / 0 |

Every order tried places the same pieces. Nothing was duplicated, and no held piece's words were in a card.

What stays held in that layout is 1,389 pieces whose chain never reaches 150 words and 18 unclear ones. Outside it, also
pieces near a deletion or another conversation, units over 120 s, and holds stored for other reasons.

## List and undo a run

Each pilot step sets a new `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID`, and only once the previous step has
drained (no admitted unit still `pending` or mid-chain). A chain only joins rows of the current run, so a run id
changed mid-chain leaves the rest of that chain refused as `would_change_existing`. Placed units' result receipts name
their conversation, and every row a run created carries its id.

- List, per owner: `users/{uid}/conversations` where `recovery_run_id == <run>` (automatic single-field index;
  `scripts/missing_target_placement_rows.py`).
  A fleet-wide `collection_group` listing needs a declared collection-group field index first.
- After a drained step, `--drained` names the rows still `waiting`. They stay under 150 words and off Home for
  good, so undo them as below. No short cards.
- Undo, per row: skip any row that now carries a user-edit marker (above) and report it. Delete the rest without a
  tombstone, as the v3 rederive undo does (`database/conversations_v3_rederive.py`), because the user never deleted
  them. Their units stay `persisted`; a later batch reprojection is not triggered by the delete.
- Turning a run off: clear the run id or remove the owner tag. Units already admitted under it are rechecked in full.

## Pilot

Nobody is switched on until every rule above passes its tests. The chief of staff approves each step. Each step sets
a new `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID`; `_OWNERS` holds tags only, never uids. After each step has
drained, run `scripts/missing_target_placement_rows.py --drained` for the account (retitle any `untitled`, undo any
`waiting`, report any `titled_early`), and look at Home on that account. There is no fleet step: going past the 26
modelled owners is a new decision.

1. **The QA account.** It holds no piece, so first make one: a desktop recording whose target is never saved.
   1. Server settings for the QA account: live cap hold on, legacy sync draining or dark, and
      `BATCH_PIPELINE_REQUIRE_LIVE_TARGET_ENABLED` on.
   2. Use up the account's live transcription allowance, so listen refuses packets and holds the audio
      (`routers/listen/receiver.py`). The held audio names the conversation listen has open as its target
      (`utils/sync/live_cap_hold.py`).
   3. Make one desktop recording of 2 to 3 minutes of continuous speech (over 150 words), no longer, with no other
      recording or conversation of the account within 20 minutes either side, on any device. Delete nothing on the
      account in the 12 h before or after.
   4. Stop. Listen deletes the empty row at session end and writes no tombstone. Check that the target id exists in
      neither `conversations` nor `deleted_conversations`.
   5. Start backlog processing for the held audio (`utils/processing_backlog_worker.py`). Batch intake carries the
      target (`utils/batch_pipeline/cap_hold_admission.py`); projection holds the unit as
      `live_target_not_persisted`.
   6. After capture end is at least 6 h old, turn placement on for the account's tag with a run id. Watch
      `path=release,outcome=released`, then `path=forward,outcome=placed`, then the title call; open Home on the
      account and check the card's title and summary, and that no task, memory, push or webhook came.
2. **The Support Pro customer.**
3. **21 non-v3 accounts** that would really get new conversations with speech (from the 2026-12-13 model: cap-hold
   16, pendant 3, desktop 2), never accounts holding 0.00 h.
4. **The 3 qualifying v3 accounts**, as their own step.
5. The owner with 953 changes stays out until the end.

Watch `outcome=conflict|privacy|error`, each refusal outcome and the `omi_batch_held_expired_units` stock. Complete
the steps before the 59-day `input_expiring` mark (earliest about 2027-01-04 for November releases). After that mark
only an operator release on the assignment leg can move a row.

Off stops both paths at the next unit. Units already reset to `pending` take today's fence and are held again.

## After the pilot

The chief of staff's decision (2026-12-13), not built: the deletion rule stays strict for the pilot, apart from this
run's own merges. Afterwards, rows deleted by any merge (smart-merge donors, record merges) stop counting as deletions
nearby; only tombstones and deleted rows without a merge marker count.
