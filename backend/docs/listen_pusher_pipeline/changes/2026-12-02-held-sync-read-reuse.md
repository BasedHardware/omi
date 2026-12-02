## Held sync callback reuses its authorization snapshot

The first delivery of a Go-eligible held sync source can reuse the source
snapshot read by its enrichment claim transaction. The callback uses the
snapshot's server revision for the custody transfer. The transfer still checks
live account deletion and the conversation tombstone, and a version conflict
takes the fresh-source path. Lost-response parking still checks live privacy
authority in its own transaction.
