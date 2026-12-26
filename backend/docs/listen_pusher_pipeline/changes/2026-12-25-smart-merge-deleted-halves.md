# A smart merge reads both deletion markers

Deleting a conversation writes `users/{uid}/deleted_conversations/{id}` first and can stop before the row says
`deleted`. [Smart merge](../conversation-lifecycle.md) now reads that marker for both halves: once when it picks the
earlier half (`utils/conversations/smart_merge.py`, before any text goes to the model) and again in the absorption transaction (`database/smart_merge.py`).

If either half is deleted, or a marker cannot be read, the merge is declined, both rows stay as they are and the
newer conversation gets its own notes. A merge that already committed and is replayed still reports
`already_absorbed`, even if the joined conversation was deleted since. The cost is four more document reads for a
merge and two for a pair that is kept apart. Go's absorption already made the same check.
