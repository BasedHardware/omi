# Keep a list when one card's notes for the summary don't decode

An owner can tell Omi what to correct in a summary. These notes are stored packed in `user_corrections`. When they
didn't decode, every list with this conversation answered 500, so one card hid all the others.

A list now serves the card without these notes. They don't change what a card shows. The stored value stays as it is.
Each case records `omi_fallback_total` with `user_corrections` to `field_omitted`.

Reading the conversation alone still fails, and so do the account export and a daily recap that needs every
conversation. A new summary or a new note is made from such a read and would replace the notes that can't be read.

The Go list does the same, and now also leaves out a row
[whose transcript part is missing or invalid](2026-12-25-unreadable-transcript-part.md), as Python does. Both are
counted by `omi_apid_conversation_list_unreadable_total`.

See `tests/unit/test_unreadable_owner_notes.py` and
`backend-go/internal/adapters/conversationviews/listunreadable_test.go`.
