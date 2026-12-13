# 2026-12-02: batch sync recordings get `audio_files`

**Problem.** The batch projection (`utils/batch_pipeline/projection.py` `persist_playback`) stored a sync
upload's playback chunks under `chunks/<uid>/<recording>/` but never projected them into the recording's
`audio_files`. Pusher does that for the live lane, and `_finalize_sync_audio_files` did it for legacy sync.
Since sync rows became v3 recordings (2026-11-19), the v3 planner has taken card audio only from
`recording.audio_files`, so every conversation built from phone-batch audio had no player.

**Change.** `utils/batch_pipeline/record_projection_rebuild.persist_sync_playback` runs after the chunk store,
in this order:

1. Consent, privacy and deletion preflight. A hold leaves cold debt and lists nothing.
2. Discover: one snapshot read plus the chunk and pack listings. A partial pack listing leaves debt.
3. Skip if the listing is unchanged.
4. `apply_projection`: CAS on the prior `audio_files`, with privacy and deletion rechecked in the transaction.
   A CAS lost twice leaves debt.
5. For a recording, a v3 wake under its own task name (`wake_key=sync-playback:<cid>`, three tries). The
   assignment wake ran before the chunks existed.

Errors never fail the projection unit. Counter: `omi_sync_playback_audio_files_total{outcome}`. Kill switch:
`SYNC_PLAYBACK_AUDIO_FILES_ENABLED`, default on.

The v3 planner now drops a retained card's prior pieces and audio aliases whose loaded recording no longer lists
that file. A chunk group that grows under a later part gets a new file id, and without this the span would
play twice.

**Consequence.** A sync recording that carries `audio_files` is kept as a donor by sync redirect custody
(`audio_or_deletion_custody`, see the 2026-11-20 v3 sync redirect custody note, now pruned, in git history), as live and legacy sync
recordings already are.

**Cold repair.** `utils/record_projection_rebuild.py` now wakes v3 after a successful rebuild and before it
retires the marker. `mark_pending` ignores rows that are not live recordings, and a failed wake keeps the
marker for the next pass. A replay whose listing is unchanged also wakes a recording. Either way, a wake lost
after the `audio_files` commit is recovered.

**Not covered.** Rows written before this change need a bounded owner-scoped backfill, which is a separate
change.
