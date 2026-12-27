# Remove Review history for items deleted in an owner cascade

When [conversation erasure](../conversation-lifecycle.md#accepted-conversation-erasure) removes
tasks or memories, the Python backend queues the affected keys for the same Review cleanup
as a direct owner deletion. The developer API can retract memories in two passes. Each
pass contributes its own keys. Merge compensation and retained items keep their history.

The worker checks holds before erasing, removes each matching undo entry as a unit and
clears the associated question text. A held or interrupted job stays pending. A failure
to record the job is logged and can leave history behind. The owner's delete still succeeds.
There is no backfill, flag or client contract change.

See the [Firestore tests](../../../tests/integration/test_review_item_erasure_emulator.py)
and [interrupted delete tests](../../../tests/unit/test_interrupted_delete.py).
