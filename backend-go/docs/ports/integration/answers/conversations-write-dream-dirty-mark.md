# Conversation edits and Dream dirty marks

[Request](../../conversations-write/requests/dream-dirty-mark.md)

Use the Dream-owned `Plan` and `Stage` port from design revision 2. `Plan` runs before the first Firestore write on each attempt of the fenced edit transaction. The cheap cohort gate does zero I/O. In the cohort, the plan reads eligibility and Dream state in that transaction.

`Stage` writes the deterministic dirty ref, score increment and due entry in the edit commit. Preserve Python's dirty-ref version and due-time rules so a concurrent Dream pass cannot clear a newer mark. The Dream owner keeps trimming outside the edit transaction.

The port is open. R1, R4, R5 and R13–R16 stay on Python until the Dream owner delivers the adapter and verifies the cohort, no-op and concurrent drain cases. Design approval covers the transaction contract.
