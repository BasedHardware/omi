# Notes on open for a card without lines

A card that holds photos and no transcript lines gets its notes on open again (`summary/stream` and `summary/open`).
It has no lines to admit, so `admit_text` no longer treats it as a card that could not be read. The builder already
works this way.

A card without lines that the builder settles is still settled on open, and a failed read is still answered the same
way. No flag, no data rewrite, no wire change.

Tests: `backend/tests/unit/test_notes_card_read.py`.
