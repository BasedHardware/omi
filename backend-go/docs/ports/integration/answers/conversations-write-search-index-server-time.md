# Search-index intent server time

Round 6 exports `docstore.ServerTimestamp` for a field value in `Tx.Merge`.
Use it for commit-side `requested_at` when wiring the production intent.
The staged adapter still uses its injected clock.
