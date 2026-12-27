# Keep the minutes of a deleted conversation out of every card, and everything else coming

A deleted conversation can be planned again from another recording of the same time. The save is refused by the deletion
marker of its id. Two things went wrong after that.

- With several recordings behind the refused conversation nothing was set aside, and the owner got no new conversations.
  The recordings that speak in its minutes are now held together, for 24 hours at a time, and everything else goes on.
- The marker stops one id, and the id is the start of the first line. The same words planned together with a neighbour,
  without one of the recordings, or in part had another id and were shown. The builder lease now remembers the minutes of
  the refused conversation (`v3_refused_talks`). While the marker stands and one of its recordings waits, no card under
  another id may newly take what any recording says in those minutes.
- The first pass had nothing to remember, so earlier speech or a second device could take the deleted words with it. New
  deletion markers keep when the conversation ended (`finished_at`) and that the builder made it (`v3_derived`). The load
  reads the markers of the time of the waiting recordings. A recording that speaks in the minutes of a deleted
  conversation, or starts to speak up to ten seconds before them, is refused by the marker, also when the original is
  erased or already has its mark. One that still goes on shows its other speech and is refused when it ends.

Speech at other times is planned as before, from its first second after the deleted conversation on, and also from a
recording that repeats the deleted conversation in part once its deletion mark (`deleted_spans`) is complete.

A conversation that waits longer than two days is counted in `omi_conversations_v3_deleted_talk_waits_total` by how long
the sound of its recordings stays.

Not covered:

- Markers from before this change have no end. They stop only recordings that start to speak within ten seconds of the
  start of the conversation.
- A line that a copy's clock puts wholly outside the deleted minutes. A clock that is off by the length of the line is
  enough, so a short last sentence is shown when a recording has nothing else of the conversation and its clock is a
  second late. Such a line cannot be told from what is said right after the conversation. It needs the deletion to mark
  the owner's other recordings.
- A recording that no longer waits and has a line of those minutes without a mark, as before.

Nothing is erased. Roll back by revert: old code ignores the new lease field and releases held recordings after a day.
