# Opening Summary uses the owner's detail view

The summary stream uses the detail page's card reader. It checks the current card, its recordings and their
deletion markers together. It checks before writing, before each title, section or final answer, and in the
save transaction. This includes cached notes and sections sent after the save.

A partial card gets no new outline or notes on open. A completed card can show the empty prompt. If the
card is still processing, the stream returns the existing error frame so the app offers Try Again.
An owner can edit the title while notes are written. The save keeps that title.

An explicit open only queues a deferred summary for a whole card. The promoted worker checks again before
processing and before saving. Other background jobs and rebuilding notes across a permanent gap are outside
this change. No new flag, stored field or index is needed.

[Stream tests](../../../tests/unit/test_summary_open_cut_card.py) cover the owner view and retry.
[Worker tests](../../../tests/unit/test_conversations_v3_unopened.py) cover deferred summaries.
[Firestore tests](../../../tests/integration/test_summary_open_delete_race_firestore.py) exercise the save.
