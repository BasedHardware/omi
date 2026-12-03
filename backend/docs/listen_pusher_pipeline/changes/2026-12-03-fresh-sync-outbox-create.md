# Fresh sync outbox creation

After late listen audio creates a sync conversation, enrichment tries a
deletion-fenced outbox create directly. The common path saves the initial
outbox read. A create collision falls back to versioned coalescing, preserving
the current wake token and the obligation's original acceptance time.

The optimization follows the fresh result of the assignment transaction.
Appends, retries, and callers that snapshot first-summary policy keep the
read-first path. The outbox contract emulator suite exercises collision and
account deletion before the create commits.
