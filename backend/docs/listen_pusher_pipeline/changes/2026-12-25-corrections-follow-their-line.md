# A text correction stays on its line when a finished conversation gains earlier speech

A correction was found by the line's place and start time. When a finished conversation gained words from before that
line, the line moved, the check failed, and the conversation showed its uncorrected text for every correction it had.
A further edit answered 409 and Undo was refused. No correction was lost: they stay stored apart from the speech.

Now the line is found by its id. Place and start are used only for a line without an id of its own. The text checks are
unchanged. Corrections hidden before this change show again, except where the card already stores the corrected line
twice: two lines with one id cannot be told apart, and such a card is not repaired.

The card builder also stored a corrected line a second time when earlier speech landed: it compared the recording's
words with the corrected ones, and moved times with rounding noise. It now compares both the words the line was heard
with and the corrected ones, and times to the microsecond (`planner.present_in`).

Same rule in the Python reader and in both Go readers. Undo follows it too; it can still refuse a line whose times got
rounding noise from a move before the correction. A merge of two conversations carries a correction to its line. It
leaves out one whose line is gone, and one that was undone and has no line. It refuses where the line may still be there
but cannot be told: a line without an id of its own whose place or start changed. Before, such a line that kept its
place was carried over even when its start had changed.

No switch; revert to undo. Checked by `tests/unit/test_agent_transcript_overlay.py`,
`tests/unit/test_dream_review_round_one.py`, `tests/unit/test_conversations_v3_corrected_card.py`, Go
`convwritestore/moved_test.go` and six new shared cases in `rowprep/testdata/cases.json`.
