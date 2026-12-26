# Retry an accepted erasure after Firestore expires its transaction

An expired transaction during gate acquisition or cascade used to reach the task handler as a generic
failure. The runner now recognizes expiry before it checks for a competing deletion, since Firestore
can report an expired read as `Aborted`. It releases the lease and records `busy` with a retry time.
Cloud Tasks can retry the same generation and the reconciler can still dispatch a new one.

The [worker response](../conversation-lifecycle.md#accepted-conversation-erasure) needs no flag or migration.
Reverting restores the previous HTTP behavior. The rollback and duplicate-delivery cases in
`tests/unit/test_conversation_delete_accept.py` use the same stored obligation.
