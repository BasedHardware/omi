# A text correction stays on its line when a finished conversation gains earlier speech

A correction was found by the line's place and start time. When a finished conversation gained words from before that
line, the line moved, the check failed, and the conversation showed its uncorrected text for every correction it had.
A further edit answered 409 and Undo was refused. No correction was lost: they stay stored apart from the speech.

Now the line is found by its id. Place and start are used only for a line without an id of its own. The text check is
unchanged, so a correction still never lands on other words. Corrections hidden before this change show again.

Same rule in the Python reader and in both Go readers. Undo and the merge of two conversations follow it too.

No switch; revert to undo. Checked by `tests/unit/test_agent_transcript_overlay.py`,
`tests/unit/test_dream_review_round_one.py`, Go `convwritestore/moved_test.go` and three new shared cases in
`rowprep/testdata/cases.json`.
