# Keep removed tasks out of later notes

The [conversation lifecycle](../conversation-lifecycle.md) now matches wording on shared transcript lines.
With task preservation enabled, a delete commits its bounded record with the task removal.
Existing task identities still work without the record. The comparison is approximate, particularly
when several similar tasks share a single line. No extra model call or new switch is involved.

The task rewrite emulator tests exercise single and bulk deletion, interruption, rewording and erasure.
