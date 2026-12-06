# One End, one conversation

See the [conversation ownership contract](../../listen_pusher_pipeline.mdx#conversation-ownership-after-end).

Reliability experiment `end_open_conversation` (no new flag). Follows
[an End with no stored text gets its conversation at once](2026-12-01-end-with-no-stored-text-gets-its-conversation.md),
which shipped on 2026-12-02 and gave two Home rows for one End in two shapes. Off, nothing below runs.

## Why one End could give two conversations

A conversation's id comes from what the path that creates it knows: the start of its first stored line for a
conversation built from stored text, the End instant for one written from live words. Stored speech is given
to a conversation by audio claims, not by time. And a builder pass decides "does a conversation hold this
speech" on the rows it loaded, which are the ones near its own pending work. So the result depended on the
order in which the End, its live words and the pieces of stored text arrived.

## Before

Shape 1: the End's conversation is written from its live words, then the stored text of that talk lands in
pieces (10 s batch units, seconds apart).

- The row's reach (the unclaimed speech it owns) began at its own start only until its first stored words
  landed. That landing cleared `v3_end_record`, and from then on the reach began after the row's end, which
  is the end of the live words. Every later piece lay inside the row's time and outside its audio claim, so
  it was nobody's: a second conversation, ended by the same End.
- The row's start is its first live word. Stored text is timed by another recogniser and can begin earlier.
  Such a line was matched to the row by time alone and written with a negative offset; on the next pass the
  row did not hold it.

Shape 2: a conversation built from stored text is open, the End closes it, and the same End carries live
words. Every live pass reads the Ends of the last ten minutes and judged "does a conversation hold this End"
against the rows it had loaded. A pass woken for other work (an upload of old audio) loads nothing near the
End, found no conversation, and wrote a second one from the live words: no transcript, the same End.

Shape 3: a conversation built from stored text is closed by the End, and earlier pieces of the same talk
land afterwards (a later unit was transcribed first). The row's reach covered only what follows its last
line. The first such piece joined by the late-speech rule, which a card may use once; the next became a
conversation of its own, which Home hides for its size. The start of the talk left the conversation.

Notes: a conversation written from live words got one summary pass at its first stored words and the one
late rewrite every card has. Text that landed in more than two pieces was in the transcript and in no
note, memory or task.

## Now: the End is the key

- `planner.Ownership`: a conversation its owner ended at a stored End carries that instant
  (`v3_manual_cut_at`, written only with the experiment on) and is the one conversation of that End,
  whether it was written from live words or built from stored text. It owns the unclaimed speech of the
  stretch that End closed, whenever it lands and in whatever order: from at most one silence gap before its
  start, bounded by the previous End and the end of an earlier conversation. It stops at the earlier of its
  End and a later row that starts at or after its last line. If two historical rows can reach the same
  unclaimed speech, the earliest End wins, followed by conversation start and ID.
  Its own audio claim does not keep it from a line it reaches; another conversation's claim does. A row no
  stored End closed (ended by silence, still open, deleted) keeps the reach it had.
- `planner.build`: such a row grows to the stored speech it is given, as a card grows to absorbed late
  speech. Its start moves back to the first stored line, stored offsets move with it, and its audio claim
  takes the unclaimed audio of the new lines.
- `end_record.free`: before a conversation is written from live words, the store is asked for the
  conversations around the End (`database.conversations_v3.overlapping`: the neighbour shape the builder's
  load already asks, six fields, no transcript, 32 rows at most), and the same three tests apply to them:
  one carries the End, one is still open before it, one overlaps the time of its words. Rows the pass
  loaded or planned are judged as the pass has them. A failed or incomplete read writes nothing: the End
  waits for a later pass or for its stored text, as it does without the record (`record_fallback`,
  outcome `degraded`).
- `end_record.caught_up`: a row written from live words keeps the instant of its last live word
  (`v3_end_words_until`) and the capture times of the live words. Stored speech must reach that instant
  and cover each live-word time within the recogniser tolerance. A late missing middle piece can complete
  this check and trigger one final pass for notes, memories and tasks. Real pauses require no stored words.
  Text that lands whole owes one pass.

Cost: one query for each pass that still has an End to write for and did not load its conversation, at
most for the ten minutes the Ends are read. It replaces the id read that such a pass made before in the
common case (a nearby conversation exists). If no nearby row holds the End, one additional bounded single-field equality query on the exact stored End instant prevents a second row after a long silence. It also respects an already deleted owner. An empty lookup precedes the existing id and tombstone checks. No new composite index. A conversation written
from live words whose text lands in several pieces costs one more summary pass than before; the duplicate
conversations of shapes 1 to 3, each with its own summary and memory passes, are gone.

## Not changed

- No device rule. Grouping joins speech of the same time from two capture devices into one conversation
  when it is stored before the End; a device test for late speech only would bring the order back in. A
  stored End carries no device today.
- Rows already written twice stay as they are; nothing merges or removes them.
- Separate legacy and v3 captures may overlap in time. Time or similar words alone cannot establish
  that two devices recorded the same event. The ownership query uses v3-derived rows and the exact End.
- A conversation ended by silence: its late speech follows `absorb_late_speech_enabled` and
  `planner.late_rewrite` as before.
- A conversation built from stored text and closed by an End gets no extra summary pass for late pieces
  beyond the existing rules (the End's live words, the one late rewrite).
- A conversation the owner deleted does not own late text. Its stored speech is kept out by the deleted
  spans on its recordings; text of the same End that lands after the delete has no such span and becomes a
  conversation. Closing this needs a deleted span kept with the stored End.
- A conversation longer than the live words an End may carry, with no stored text at End: speech from more
  than one silence gap before the first live word joins by the late-speech rule or stands alone.

## Readback

Log lines `event=v3_end_record outcome=skipped reason=stored_has_conversation|stored_open_conversation|stored_overlap`,
`outcome=store_read_error`, `outcome=store_read_incomplete` (counts only). Pipeline lab scenario pairs
`end_stored_text_in_pieces_live_words` / `end_stored_text_in_pieces_waits` and
`end_then_pass_for_old_audio_live_words` / `end_then_pass_for_old_audio_waits`: with the live words, as
without them, one conversation carries the End. `end_then_earlier_text_out_of_order`: three files of one
talk landing newest first around the End end up in the one conversation that End closed.

## Rollback

Deactivate the `end_open_conversation` rule for the account. Rows that carry an End keep the wider reach
while they exist (it is keyed on the row's field, as the first reach rule was).
