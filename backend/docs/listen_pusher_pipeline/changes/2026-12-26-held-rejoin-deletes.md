# Held audio rejoins and what the owner deleted

A phone can return the text of held audio after its owner deleted a conversation of the same recording.
[Rejoin](../sync-and-recovery.md#held-audio-replay-acknowledgement) reads the deleted intervals of the recording
(`deleted_spans`, `send_blocked_spans`, and claims whose conversation has a deletion mark) and the times of the marks.
`recording_cuts.owner_deletions` is the one place that decides, and it only reads.

If its owner deleted nothing of the recording, the lines join it as before. Otherwise the recording is not written at
all: it stays hidden, its cuts stay as they are and an erasure that is due stays due. The lines that remain become a
conversation of their own.

- **Part of the recording is deleted.** A line that touches a deleted interval is left out, by the rule transcripts are
  shown with (`project_intervals`).
- **No conversation from before the last delete is left on it.** The recording counts as deleted up to that moment, like
  its audio. A line that touches the time before it is left out. A line that begins at that moment or later is kept. A
  conversation that began later does not change this.
- **Older phones** (`client_session_id` begins with `held-live-`) count offsets from the first unit of their group and may
  send the start of a later one. A line can be earlier than the request says, but not earlier than its units. It is
  kept only if it touches nothing deleted at either time, and left out only if one deleted interval touches it at both.
  Deleted intervals that meet count as one. If any line is in doubt, the answer is 409 and all units stay held.
- **A unit has no capture time, or one that cannot be right.** Nothing says when its lines were spoken, so the answer is
  409 and all units of the request stay held.
- **The sound was erased since.** The purge keeps the recording's deleted intervals and writes a mark of its own,
  `by_audio_purge`, also on the recordings whose sound it erased with this one. The time of that mark is not the time of a
  delete, so the rules above still decide.
- **Nothing is left of the request.** 404, and the units become `conversation_deleted`
  (`batch_pipeline_recovery.retire_deleted_held_units`), also when the recording is gone and the owner's mark is later than
  the beginning of every line. A mark without a date counts from the moment it was written. The units leave the held list,
  so the phone does not send them again. A late copy of the request gets 409 `unit_not_held`.
  The same transaction asks for the erasure of their staged sound (`erasure_requested` on its artifact rows). The next
  artifact cleanup takes it, or the first one after a legal hold ends. The sound of the recording itself is not touched.
- **Not the owner's delete.** `recording_cuts.written_by_merge` tells the mark of a merge. An interval whose conversation
  a merge took in is not cut, and units of a recording that a merge took away stay held (409). A backfill donor is never
  deleted whole, because undo can restore it.
- **Not decided yet.** 409 `replay_not_persisted`, and the units stay held: no conversation from before the last delete is
  left and the builder still owes the recording a pass, the times of an interval or of the lines cannot be read, an erasure
  is owed or done and no interval says of what, the mark of an erased recording does not say that the purge wrote it and a
  line begins before it, or the recording is gone and its mark is missing or earlier than a line.

The new conversation begins with its first line and ends with its last. Its title and overview quote only its own lines.
It is locked when the recording is locked. Its id comes from the owner, the recording and the units, so a repeat finds
it, also from another phone or after a reinstall. The transaction that creates it also releases the units
(`batch_pipeline_recovery.stage_held_release`), all or none: a failure leaves the units held and no conversation, so
these words are never stored while their units can still be sent again. A join still writes the lines first and
releases the units after that, as before. The transaction reads the marks again: a delete that lands meanwhile gives
409, or 404 as above if it covers every line. One that lands during a join gives 409. A unit that is no longer held
gives 409 `unit_not_held`. It also asks whether the account and the recording allow text: if one of them does not
(deletion pending, migrating, storage or recording policy), the answer is 409 and nothing is stored. An account that is
being wiped gets 403, as on every other write.

The answer names the recording the phone asked for, not the new conversation, because released phones accept nothing
else. The new conversation reaches them with the next list.

The new conversation holds text only, like any other that a phone makes from held audio.

`omi_held_replay_deleted_text_total` counts requests, without identity or content: `outcome="refused"` when the units
were retired, `outcome="part_left_out"` when only some lines were stored. No new flag or index.

Tests: [emulator](../../../tests/integration/test_held_rejoin_emulator.py), run by the emulator proofs.
