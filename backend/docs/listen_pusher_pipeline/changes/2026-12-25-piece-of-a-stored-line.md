# A finished card no longer shows a piece of a line again (2026-12-25)

A finished card keeps its stored lines and gets new ones appended. A line already there was recognised when it was
the same text, or at least 92% the same. When the batch pass split one stored live line in two, the long piece was
recognised and the short tail was appended, so the card said those words twice.

`present_in` in `utils/conversations/v3/planner.py` now also recognises a line of at least four words that stand in
a row in a stored line, inside that line's time (two seconds of slack). Case and punctuation do not count. It is
off where the fuzzy match is off (lines of a paired source that no receipt corroborated). Shorter lines, and lines
the batch pass heard differently, are still appended.

Test: `test_a_piece_of_a_stored_line_is_not_shown_twice`.
