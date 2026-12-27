# Keep the minutes of a deleted conversation out of every card, and everything else coming

A deleted conversation can be planned again from another recording of the same time. The save is refused by the deletion
marker of its id. Two things went wrong after that.

- With several recordings behind the refused conversation nothing was set aside, and the owner got no new conversations.
  The recordings that speak in its minutes are now held together, for 24 hours at a time, and everything else goes on.
- The marker stops one id, and the id is the start of the first line. The same words planned together with a neighbour,
  without one of the recordings, or in part had another id and were shown. The builder lease now remembers the minutes of
  the refused conversation (`v3_refused_talks`). While the marker stands and one of its recordings waits, no card under
  another id may newly take what any recording says in those minutes.
- The first pass had nothing to remember, so earlier speech or a second device could take the deleted words with it. The
  load now reads the deletion markers by the time their conversation began, once for all waiting recordings that start to
  speak within ten seconds of it, and the save is refused by the marker it finds.

Speech at other times is planned as before, also from a recording that repeats the deleted conversation in part once its
deletion mark (`deleted_spans`) is complete. New deletion markers keep when the conversation ended (`finished_at`) and
that the builder made it (`v3_derived`).

A conversation that waits longer than two days is counted in `omi_conversations_v3_deleted_talk_waits_total` by how long
the sound of its recordings stays.

Not covered: a copy by a clock that is more than ten seconds off, when nothing is remembered, and a line that another
clock, six seconds off or more, puts wholly beside the deleted minutes. Counting the minutes wider for other recordings
was tried and left out: a recording that goes straight on after them, as a reconnect makes, would wait too. Both need the
deletion to mark the owner's other recordings.

Nothing is erased. Roll back by revert: old code ignores the new lease field and releases held recordings after a day.
