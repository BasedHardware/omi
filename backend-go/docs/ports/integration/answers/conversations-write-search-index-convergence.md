# Search convergence

[Request](../../conversations-write/requests/search-index-convergence.md)

Status: open

Require a durable intent keyed by conversation and committed version before handing off edits. The consumer must converge to current state across repeated or out-of-order jobs. Existing reconciler coverage is unverified.
