# Conversation edit store

One fenced commit reads the tombstone and conversation, then applies a
field patch with the full Firestore version. Dream plans before any writes.
The conversation, Dream mark and search job commit together when applicable.
Redis hints run after commit.

The emulator tests cover deletion and stale preconditions, recovery replies,
native visibility clearing, app-array edits, and effect rollback.
