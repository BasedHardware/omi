# Held backlog units whose live target never persisted are placed by their own time

Contract: [batch-pipeline.md](../batch-pipeline.md#held-backlog-units-whose-live-target-never-persisted).

## Problem

A batch unit names the conversation that was open at capture time (`projection_binding.target_conversation_id`).
With `require_live_target` on, assignment refuses to create a row while that named row is absent
(`live_target_not_persisted`), because listen might still persist it and a new row would then be its twin. Backlog
units (capture ended 6 h or more ago) are held at once as `quarantine_held`, and release needs the target to exist
and be `completed`. So these holds never release; after 7 days they are stamped `held_expired`.

A read-only prod audit on 2026-12-13 counted about 68k held units with speech (252 h, 592 owners). About 97% of the
sampled targets do not exist and have no deletion tombstone: the live session was capped, or a desktop session never
persisted its row.

## What changes

Nothing is released by itself. The every-minute held scan and the nightly redrive decide as before.

- **One operator command.** `scripts/missing_target_release.py` releases one account's held pieces, oldest first, at
  most 4 in flight, and follows each until it settles. Dry run is the default. It refuses an account whose tag is not
  in `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS` (`sha256(uid)[:12]`, no wildcard), and it needs
  `BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED=true` and a run id. All state is in Firestore, so after a stop the
  same command picks up the pieces in flight and goes on.
- **Release** (`missing_target_placement.release`). `ProjectionReleaseStore.release` takes the question "may this
  unit be placed?" from the command in place of "was its target restored?". Its other fences are unchanged: privacy,
  binding and owner, `recovery_state`, operator intents, three releases at most. Such a call resets the unit or
  changes nothing.
- **Projection** (`assign_or_place`). Only for a released unit (`projection_redriven_at`) of an admitted owner, not
  record-origin, whose capture ended at least 6 h ago: on `live_target_not_persisted`, assignment runs once more
  without the live-target fence and takes its ordinary missing-target path. A tombstoned target still supersedes, and
  a deletion that lands between the two attempts wins through the privacy fence.
- **Stored hold reason.** A held receipt stores `hold_reason` and, for an assignment conflict,
  `hold_conflict_subtype`. A multipart summary names its first held part. Holds from before this change have neither;
  they qualify only when the receipt names a part, or the head carries the conflict's stamp
  (`releasable_hold`). A parked head, a poison head and a payload-contract hold never qualify.

### The guard

`utils/batch_pipeline/missing_target_placement_guard.py` makes one decision, asked about the piece and about every
neighbour whose words it counts. Only clean chains are placed; everything else stays held with a reason:

- `deleted_nearby`: a tombstone or soft-deleted conversation of the owner created within 12 h either side of the piece
  or touching its audio, a tombstone whose `created_at` is empty (deleted at an unknown time, so it may lie next to
  any piece of the account), a full page of 32 tombstones, or a capture before 2026-10-10 03:03:09Z (tombstones store
  `created_at` only since #21000's deploy at 2026-10-09 15:03:09Z, plus the 12 h). One exception: a row this run
  created and its own merge absorbed into a live row of this run. In a sample of 10,824 recent conversations, 4 ran
  over 12 h (all desktop), the longest 18.6 h.
- `near_existing`: any other conversation within 120 s, from any source, unless this run is building it from the same
  capture and no user edited it.
- `unclear`: an untrusted clock, over 120 s of audio, another source, device or lock state within 120 s, or the same
  audio held twice.
- `scrap`: the chain (clean pieces linked by gaps under 120 s, starts within 10 min) has under `MIN_HOME_WORDS` (150)
  words. Words are what sync admission leaves. A neighbour counts only if it landed in a row of this run, or will:
  released, or held for a stored reason release takes back, **and the write's own fence accepts it** (`writable`:
  every input id, the ledger and the owner, the same check the write makes). A neighbour the write would refuse is not
  counted, so its chain is skipped whole instead of landing short.
- `unreadable`: a neighbour that already landed has a transcript that cannot be read. Its words are in the card but
  cannot be counted, so the command stops the account and says so. No later piece is refused or spends a release.
- `window_full`: more than 256 units, 256 conversations, or 1,024 conversations by `created_at` around the piece.
- `would_change_existing`: inside the assignment transaction, the plan would touch a row that is not this run's, or
  one the user edited.

### The cards

- Under 150 words a card stays off Home (`below_word_minimum`) and is listed once a join brings it to 150
  (`assignment_policy.gate_placed_home`). Home's date drill-in still shows it, as it shows v3's short rows.
- They carry `processing_tier: historical`, `terminal_no_derived_effects` and `recovery_run_id`, and skip v3 intake.
  `process_conversation` returns early for them: no tasks, memories, apps, folders, exports, webhooks or
  notifications. An ordinary row never absorbs one (`placed_donors`), and ordinary speech joining one keeps it quiet.
- Each gets one title and summary from the idle backlog's `title_emoji` call (`overview: true` keeps the summary),
  none while it is off Home, up to 3 tries. A card titled before its last piece joined is listed as `titled_early`.
  A card whose call failed or came back incomplete keeps its stand-in title, and Home's apps drop it as noise
  (`home_step: noise`). Once every piece settled, `--apply` gives each such card up to 3 more calls through the same
  enrichment path, and a later rerun with the same run id tries again. A card still untitled is reported as
  `untitled`, the account is not `drained`, and the command exits 1.
- **Two things a historical card can still do today**, as any historical conversation can: appear in a daily recap
  the user creates again for that old day, and trigger the "summary is ready" push when it is among a new owner's
  first three conversations. Check the account's age before its step.

Counter `omi_batch_pipeline_missing_target_placement_total{outcome}` counts what projection decided, with no owner or
unit id.

## The run id

**One fixed id for the whole pilot.** Every card carries it, and placement joins and recognises its own merges only
under it, so a new id would turn the first cards into somebody else's. The command refuses to start while the account
holds a card of another id, and stops (`other_run`) if one appears. The id in the operator's shell and the id on the
projection service must be the same.

## Run one account

```
python scripts/missing_target_release.py --uid <uid>            # dry run: the report, nothing written
python scripts/missing_target_release.py --uid <uid> --apply
```

The dry run needs `GCP_AGENT_TIER=ro-prod` or `prod-operator`; every other mode needs `prod-operator`. Both need
`ENCRYPTION_SECRET` set, because the shared modules refuse to load without it, and both print the
same report:

- `held`: the account's missing-target pieces still held; `releasable` of them could go now;
- `refused`: the rest by reason, the guard's and release's own (`target_exists`, `target_deleted`, `privacy`,
  `blocked` (the write would refuse it), `input_expiring`, `no_releases_left`, `not_admitted`);
- `held_for_other_reasons`: holds this command never touches;
- `waiting`: released and not settled yet;
- `cards`, `short_cards`, `cards_by_state`, and the ids to look at (`short`, `titled_early`, `untitled`);
- `drained`: nothing is releasable or waiting, and no card is untitled. Drained with short cards exits 1, and so
  does any untitled card.

`--apply` adds `released`, `landed`, `returned`, `title_retries` and `stop`: `unreadable`, `not_placing` (the service has the switch,
the tag or the run id off), `stalled` (nothing settled for 30 min) or `other_run`.

The dry run reads no transcript, so a piece whose chain is too short shows as releasable until it is tried once.
Transcripts of landed pieces are due for cleanup 24 h after upload. Finish an account in one sitting.

## Undo

```
python scripts/missing_target_release.py --uid <uid> --undo
python scripts/missing_target_release.py --uid <uid> --redo
```

Undo hides the run's cards from Home (`home_hidden`, reason `placement_undone`). It deletes nothing, and the pieces
stay as they are, so no word is lost. Like any hidden row, the card can still be found in the date drill-in and in
search. Cards that are already off Home stay as they are. A card the user edited stays on Home and is counted
(`user_edited`, any of `OWNER_EDIT_FIELDS`); so does the card a user merge made from a placed card, which keeps the
run id (`user_merged`). Redo lists exactly the cards undo hid, with the same words and titles. Both refuse to run
while pieces are in flight, and undo checks again right before each card it hides and once more at the end; a card
another operator's `--apply` landed meanwhile is listed and hidden too. `--apply` refuses while undone cards exist.
New ordinary speech never joins an undone card: it gets its own card, as on main.

Undo cannot take back the playback audio already stored, minutes already charged, the title call already made, or
the card's presence in search and in Home's date view, which still show it.

## What lands, what stays held

Replayed with the command on the pilot's real layout: 25 accounts, 10,258 pieces, shifted dates and made-up words.
Titles arrive at once or late; holds carry no reason, as production stores them today.

| Run (4 in flight) | Pieces placed | Cards | Cards under 150 words |
|---|---|---|---|
| Normal, titles late / at once | 8,851 / 8,851 | 249 / 272 | 0 / 0 |
| Stopped 144 times and resumed, 50 runs | 8,851 each order | 517 in two orders | 0 |
| Undo, then redo | 8,851 | 249, all the same after redo | 0 |
| One deletion mid-run per account, 200 runs | fewer, near the deletion | 1,387 | 12 |

No run doubled or lost a word, brought deleted words back or changed an existing conversation. 1,389 scraps and 18
unclear pieces stay held.

A deletion mid-run can strand a card whose chain is half landed: it stays off Home and the report names it. Time order
with 1 or 4 in flight strands under 1% of cards; 32 in flight stranded 102 of 1,583, so do not raise `--window`.

## Pilot

Nobody is switched on until the chief of staff approves each step: dry run, `--apply`, read the report, look at Home.

1. **The QA account.** It holds no piece, so first make one: a desktop recording whose target is never saved.
   1. Server settings for the QA account: live cap hold on, legacy sync draining or dark, and
      `BATCH_PIPELINE_REQUIRE_LIVE_TARGET_ENABLED` on.
   2. Use up the account's live transcription allowance, so listen refuses packets and holds the audio
      (`routers/listen/receiver.py`). The held audio names the conversation listen has open as its target
      (`utils/sync/live_cap_hold.py`).
   3. Make one desktop recording of 2 to 3 minutes of continuous speech (over 150 words), with no other recording or
      conversation of the account within 20 minutes either side. Delete nothing on the account within 12 h.
   4. Stop. Check that the target id exists in neither `conversations` nor `deleted_conversations`.
   5. Start backlog processing for the held audio (`utils/processing_backlog_worker.py`). Projection holds the unit as
      `live_target_not_persisted`.
   6. Once the capture is 6 h old, run the command. Open Home and check the card's title and summary, and that no
      task, memory, push or webhook came.
2. **The Support Pro customer.**
3. **21 non-v3 accounts** that would really get new conversations with speech.
4. **The 3 qualifying v3 accounts.**
5. The owner with 953 changes stays out until the end.

Finish before the 59-day `input_expiring` mark (earliest about 2027-01-04); the command reports such pieces and does
not release them. Switching the flag off stops placement at the next piece; a released piece is then held again.

## After the pilot

The chief of staff's decision (2026-12-13), not built: the deletion rule stays strict for the pilot, apart from this
run's own merges. Afterwards, rows deleted by any merge stop counting as deletions nearby; only tombstones and deleted
rows without a merge marker count.
