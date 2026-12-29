# Close rejected listen recordings

Listen now tracks each new server ID through the
[batch admission check](../record-admission.md#server-batch-only-capture-by-platform).
When a create succeeds but admission fails, a background task waits for the write,
closes the audio archive and asks the existing transaction to delete the empty
row and mark its session discarded. Both transactions keep a row that another
connection has taken over. A later successful attempt can take audio
immediately. Cancelling the socket leaves the cleanup running.

A connection holding a producer token gives a timed split two seconds to find a
compatible successor before returning to the handover poll. This deadline ends
before a producer claim or pointer write. The three attempts and the one-minute
retry delay are unchanged. This applies to new attempts on rollout, with no new
flag or migration.

[Controller and emulator tests](../../../tests/unit/test_listen_generation_cleanup.py)
cover cancellation, handover and the transactional checks for incoming content.
