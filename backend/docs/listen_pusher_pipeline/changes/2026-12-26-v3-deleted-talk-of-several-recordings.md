# Hold every recording of a deleted conversation, and keep its words out of other cards

A deleted conversation can be planned again from another recording of the same time. The save is refused by the deletion
marker of its id. Two things went wrong after that.

- With several recordings behind the refused conversation nothing was set aside, and the owner got no new conversations.
  They are now held together, for 24 hours at a time, and everything independent of them goes on.
- The marker stops one id, and the id is the start of the first line. The same words planned together with a neighbour,
  without one of the recordings, or in part had another id and were shown. The builder lease now remembers the refused
  minutes per recording (`v3_refused_talks`), and no card under another id may newly take words of those minutes while
  the marker stands. Words that a deletion mark on the recording covers do not count, so speech beside the deleted
  minutes is shown once the mark is complete.

A recording that waits longer than two days is counted in `omi_conversations_v3_deleted_talk_waits_total` by how long
its sound stays.

Not covered: a second recording of the same words that was never refused itself and does not meet the remembered minutes
is not recognised. That needs the deletion to mark the owner's other recordings.

Nothing is erased. Roll back by revert: old code ignores the new lease field and releases held recordings after a day.
