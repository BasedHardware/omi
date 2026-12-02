# One End, one conversation

Reliability experiment `end_open_conversation` (no new flag). Follows
[an End with no stored text gets its conversation at once](2026-12-01-end-with-no-stored-text-gets-its-conversation.md),
which shipped on 2026-12-02 and gave two Home rows for one End in two shapes. Off, nothing below runs.

## Before

Shape 1: the End's conversation is written from its live words, then the stored text of that talk lands in
pieces (10 s batch units, seconds apart).

- The row's reach (the unclaimed speech it owns) began at its own start only until its first stored words
  landed. That landing cleared `v3_end_record`, and from then on the reach began after the row's end, which
  is the end of the live words. Every later piece lay inside the row's time and outside its audio claim, so
  it was nobody's: a second conversation, ended by the same End.
- The row's start is its first live word. Stored text is timed by another recogniser and can begin earlier
  (0.65 s in production). Such a line was matched to the row by time alone and written with a negative
  offset; on the next pass the row did not hold it.

Shape 2: a conversation built from stored text is open, the End closes it, and the same End carries live
words. Every live pass reads the Ends of the last ten minutes and judged "does a conversation hold this End"
against the rows it had loaded. A pass woken for other work (an upload of old audio) loads nothing near the
End, found no conversation, and wrote a second one from the live words: no transcript, the same End.

## Now

- `planner.Ownership`: a row that carries the `v3_end_record` field (true or false, so only a row written
  from live words) keeps its reach over its whole time for as long as it lives: from at most one silence gap
  before its start, never before the previous End or the end of a conversation that started earlier, up to
  its End. Its own audio claim does not keep it from a line it reaches; another conversation's claim does.
  Every other row keeps the reach it had (after its last line, before its End).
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

Cost: one query for each pass that still has an End to write for and did not load its conversation, at
most for the ten minutes the Ends are read. It replaces the id read that such a pass made before in the
common case (the conversation exists), and precedes it otherwise. No new index.

## Not changed

- Rows already written twice stay as they are; nothing merges or removes them.
- The summary rules. A conversation whose stored text lands in more than two pieces still gets its notes
  and memories from the first landing and one late rewrite (`planner.late_rewrite`), with or without live
  words: scenario `end_stored_text_in_pieces_waits` shows the same on the baseline.
- A record the owner deleted does not own late text (a deleted row never reaches).

## Readback

Log lines `event=v3_end_record outcome=skipped reason=stored_has_conversation|stored_open_conversation|stored_overlap`,
`outcome=store_read_error`, `outcome=store_read_incomplete` (counts only). Pipeline lab scenario pairs
`end_stored_text_in_pieces_live_words` / `end_stored_text_in_pieces_waits` and
`end_then_pass_for_old_audio_live_words` / `end_then_pass_for_old_audio_waits`: with the live words, as
without them, one conversation carries the End.

## Rollback

Deactivate the `end_open_conversation` rule for the account. Rows written from live words keep the wider
reach while they exist (it is keyed on the row's field, as the first reach rule was).
