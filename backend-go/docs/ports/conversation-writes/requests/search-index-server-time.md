# Search-index intent server time

To the docstore owner. Export `docstore.ServerTimestamp`, backed by the SDK
sentinel, for use as a field value in `Tx.Merge`. The approved search-index
intent requires commit-side `requested_at`. The staged adapter uses the injected
clock for emulator verification while the production mount remains gated.
