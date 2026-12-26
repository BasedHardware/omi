# Keep the End instant on a conversation whose last line runs past the End

Under `end_open_conversation` the conversation an End closed carries that End's instant (`v3_manual_cut_at`), and the
app finds the result of its End by it. `outline.stretches` puts a line on the side of the End where it starts, so the
last line may finish after the End. The stamp looked for the first End at or after the *end* of the last speech: such a
conversation was closed by its End but carried no instant, or the instant of the next End.

`planner.ending_cut` now takes the first End after the *start* of the last line. How long a stretch stays open is still
counted from the end of its last speech. The End it finds is never later than the one found before.

These conversations now also get what the instant already gives every other one: unclaimed speech from before the End
that lands later joins them, their summary may read that End's live words that no stored line covers, no second
conversation is written for the same End, and time to summary counts from the End.

No flag of its own: with the experiment off there are no owner-level Ends and nothing changes. Conversations stored
without the instant are not rewritten.

[Builder tests](../../../tests/unit/test_reliability_experiment_end_record_one_row.py) cover a line across the End, two
Ends, a line begun after the End, no End, and late speech from both sides.
