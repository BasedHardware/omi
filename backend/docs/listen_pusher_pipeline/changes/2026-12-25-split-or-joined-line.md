# A finished card no longer repeats a line that was split or joined (2026-12-25)

A finished card keeps its stored lines and gets new ones appended. A line already there was recognised when it was
the same text, or at least 92% the same. When the batch pass split one stored live line in two, the long piece was
recognised and the short tail was appended, so the card said those words twice.

The same happened to a line that joined two stored ones.

`present_in` in `utils/conversations/v3/planner.py` now also recognises a line of at least four words that the stored
lines at its time (two seconds of slack) already say in a row. Case and punctuation do not count. It is off where the
fuzzy match is off (lines of a paired source that no receipt corroborated). Shorter lines, and lines the batch pass
heard differently, are still appended.

Test: `test_a_line_the_batch_pass_split_or_joined_is_not_shown_twice`.
