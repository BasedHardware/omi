# Observe recording state without changing Home

SCA-11601 adds a [recording shadow](../conversation-lifecycle.md#recording-shadow)
to compare durable checkpoints with Home. Chunk settlement retains its existing SQL.
Both switches default on. Approve storage cost before deployment or set
`GO_ALLOWANCE_COLDLINE_COPY_ENABLED=false` to prevent copies. The existing purge gate covers both prefixes even after rollback.

The Go recording rules test every state pair. Worker tests race two outbox drains,
and the storage and privacy adapter tests cover generation matching and sibling isolation.
