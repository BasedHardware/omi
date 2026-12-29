# Save cards of text that waited over a day without sending anything

When a stopped Home builder runs again, it makes all of an account's overdue cards at once. Each of them
sent what a new conversation sends: a push, the person's webhooks and apps, and tasks, for talks that are
days or weeks old.

`utils/conversations/v3/quiet_late.py` now marks such a card `v3_quiet_repair` when the builder finishes it
for the first time and its newest text has been ready for more than a day. Notes and memories are written
as usual. Every way out already checks the mark, and the card keeps it through later rebuilds, late words
and a new title. The person's own "regenerate" clears it, and that is also how tasks can still be made.

The day counts from when the text was ready, not from the talk: the stamp of the write that stored the words,
else since when the recording has waited for the builder, else its last write. The end of the card is a lower
bound. A card that waited for a repair of missing audio counts from the end of that repair, also when it found
no new words: `record_audio_partial.applied_at` now keeps that time. A repair that ended before this change has no
stamp, so its card counts from its text and can turn out quiet. A repair that starts and ends in one write, for audio
the phone sent twice, held nothing and moves nothing. So a phone that uploads an old recording late gets an ordinary
card, and so do new talks on the same account. A card whose notes are already written and a history backfill are left
alone.

When the person regenerates a quiet card, its tasks are made. Their webhooks and creation apps still do not get it:
the same write sets `v3_created_withheld`, so an old talk is never announced as a new one.

There is no switch. To undo it, revert the change: cards already marked stay quiet. Count marked cards in the
`event=v3_quiet_late cards=N` log line. The latency metrics show slow values while an account catches up.

Checked by `tests/unit/test_conversations_v3_quiet_late.py` (real builder pass and commit) and by
`testing/e2e/test_conversation_processing.py`, which writes the notes, renames the card and rebuilds it: no
push, webhook, app run or task. The same talk uploaded an hour ago does send, so the test sees what it blocks.
