# Keep removed tasks out of later notes

The [conversation lifecycle](../conversation-lifecycle.md) now matches wording on shared transcript lines.
With task preservation enabled, a delete commits its bounded record with the task removal.
Existing task identities still work without the record. The comparison is approximate, particularly
when several similar tasks share a single line. No extra model call or new switch is involved.

If Firestore rejects a delete, merge or rewrite for document size, it retries without extending the
conversation’s receipt. Existing target history stays intact. A projection counts the stored record when sizing the rebuilt conversation.
Undo refuses to replace a record that changed during a rebuild. A contended delete uses the shared
transaction retry budget and returns a retryable response if that budget runs out.

The task rewrite emulator tests exercise single and bulk deletion, interruption, rewording and erasure.
