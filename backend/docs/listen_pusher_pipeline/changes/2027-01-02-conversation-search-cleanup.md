# Conversation search cleanup and refresh

App and developer deletes record intent before search cleanup. They keep the parent row until summary and transcript vector removal succeeds so a retry can find it even without the erasure runner. Cascade deletes cancel reminders and keep task IDs available if vector deletion fails. Merge cleanup also requires both search deletes before removing a source or rollback target.

Successful reprocessing schedules summary indexing after persistence. A discarded row waits for restore, and a new merge target waits for the merge to commit. Deferred finalization and smart merge keep their own indexing checkpoints. The existing Pinecone switch still controls provider calls. No rollout or flag change is included.

See the [HTTP deletion tests](../../../tests/unit/test_conversation_delete_wire_contract.py), [merge tests](../../../tests/unit/test_merge_conversations_canonical_delete.py) and [restore tests](../../../tests/unit/test_reprocess_restore_visibility.py).
