# Refresh notes after a transcript edit

A reprocess reads the words the owner sees. The saved speaker result identifies the original
speech that remains in storage. The save transaction checks both versions, the edit history,
the manual speaker assignments and the conversation identity. A changed input leaves the
old note and search entry intact. Automatic voice matching leaves manual decisions alone.

The [response contract](../conversation-lifecycle.md#summary-progress-streams) covers both
transports. The change adds no flag and schedules no replay of previous failures.

[Persistence tests](../../../tests/unit/test_reprocess_corrections.py) exercise correction,
undo, speaker assignment, search and concurrent writes. [Stream tests](../../../tests/unit/test_reprocess_stream.py)
cover corrected model input and the error frame.
