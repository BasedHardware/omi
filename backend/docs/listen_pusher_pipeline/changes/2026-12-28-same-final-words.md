# Keep the phone transcript when a sealed recording repeats its words

A finished manual conversation can receive one final turn after it has already stored the same
recording's phone lines. The retained card compares all the phone words in order, including
repetitions, with that whole turn. Each phone line must overlap the turn for at least 90% of its
duration. The comparison ignores case, ordinary whitespace and word-final periods, commas,
question marks and exclamation marks. Characters outside the word matcher still participate,
including signs, currency, percentages and digits in any script. A mismatch uses the usual append logic.

The matching path keeps the published lines and their speaker assignments. It does not transfer
speaker identity across scopes. Claims and audio placement still use the full incoming window.
Identical transcripts can correspond to different occurrences of a repeated phrase when each
recognizer misses a different occurrence.

This change introduces no flag or backfill. Existing doubled transcripts stay intact.
A later projection or an older worker can still append a second copy. The card does not inherit
a speaker recognized only in the final turn.
[Planner and storage tests](../../../tests/unit/test_conversations_v3_equal_final_turn.py)
cover the final projection, summary coverage and subsequent builds.
