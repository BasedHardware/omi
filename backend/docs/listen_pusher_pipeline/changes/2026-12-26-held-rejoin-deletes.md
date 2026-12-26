# Held audio rejoins and what the owner deleted

A phone can return the text of held audio after its owner deleted a conversation of the same recording.
[Rejoin](../sync-and-recovery.md#held-audio-replay-acknowledgement) reads the deleted intervals of the recording
(`deleted_spans`, `send_blocked_spans`, and claims whose conversation has a deletion mark) and the marks' times.
`recording_cuts.owner_deletions` is the one place that decides, and it only reads.

- **Part of the recording is deleted.** A line that touches a deleted interval is left out, by the rule transcripts are
  shown with (`project_intervals`). The other lines are stored and all jobs are acknowledged.
- **No conversation is left on it.** The recording counts as deleted up to the last delete, like its audio. Lines from
  before that moment are left out. Lines recorded later are stored as a conversation, and the audio erasure that was due
  for the recording is called off, because it would take the new speech too.
- **Nothing is left of the request.** 404, and the jobs become `conversation_deleted`. They leave the held list, so the
  phone does not send them again. A late copy of the request gets 409 `unit_not_held` and changes nothing.
- **Not the owner's delete.** An interval whose conversation a merge took in is not cut. A backfill donor is never
  deleted whole, because undo can restore it.
- **Not decided yet.** 409 `replay_not_persisted`, and the jobs stay held: the builder still owes the recording a pass,
  its audio is kept until a date, or the times of an interval cannot be read.

The title and overview quote no stored line that lies in a deleted interval. The stored lines themselves do not change
here, because a legal hold can forbid that.

`omi_held_replay_deleted_text_total` counts requests, without identity or content: `outcome="refused"` when the jobs were
retired, `outcome="part_left_out"` when only some lines were stored. No new flag or index.

Tests: [emulator](../../../tests/integration/test_held_rejoin_emulator.py), now part of the emulator proofs.
