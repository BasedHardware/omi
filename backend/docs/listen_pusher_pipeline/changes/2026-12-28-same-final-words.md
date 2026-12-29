# Keep matching phone lines on the first final projection

A finished manual card can receive one final turn from its only recording after it has stored
the phone transcript. The planner checks the first sealed projection only, at content revision
two and projection revision one. At least two ordered phone lines and eight words are required.
The card start must stay fixed. Each line must have at least 90% of its duration inside the turn.
A word here is a whitespace piece containing a letter or number. Standalone symbols also count
for equality.

Only a completed card with notes covering its last phone line and no pending work or failure
qualifies. Transcription, outline or processing failures, exhausted attempts and missing notes
retain the ordinary append path. The transcript may repeat while the existing notes worker
[recovers](../../../tests/unit/test_conversations_v3_final_turn_recovery.py).

The planner compares the original text before edits, joining phone lines with a space. All
whitespace pieces must match in order and count. One final period, comma, question mark or
exclamation mark directly after a letter may differ. A reversible first-letter case change is
allowed unless the previous piece contains a digit or the rest of the piece contains a capital.
This can still equate a name and a common word such as May and may. No Unicode normalization
is applied. Two distinct known people across the phone lines and the final turn keep the
ordinary append rules, even if the final speaker is unknown.

The planner runs the card's quality filters on the matching phone lines before accepting them.
If the filters change or remove any line, the planner filters the ordinary append result instead.
This keeps the complete final turn available when a short instruction would otherwise disappear.

Matching keeps the phone timestamps, speaker assignments, edits, IDs and references. A voice
recognized only by the final pass does not appear on the card. Audio placement and claims still
use the full window. A later identical projection or an older worker can append both versions
again. Already doubled cards stay as they are. There is no new flag or backfill.

[Planner and storage tests](../../../tests/unit/test_conversations_v3_equal_final_turn.py)
cover both directions of number and operator changes, line joins, recovery and retries.
