# Count settled `session_chunks` rows past retention, and add a command that deletes them

- **Date:** 2027-01-02
- **Area:** Go Batch session log (`backend-go/internal/adapters/sessionstore/chunk_retention.go`, `backend-go/cmd/workerd/session_chunk_retention.go`, `session_chunk_prune.go`)

## Summary

Nothing deletes a `session_chunks` row except an owner's own deletion, so the table only grows. The [rules for what may go, and what changes once a row is gone](../../../../backend-go/internal/adapters/sessionstore/README.md#chunk-retention) are in the session log's README.

- **A background count, on by default.** One workerd replica walks the table and counts eligible rows. It deletes nothing, and no setting changes that. `GO_SESSION_CHUNKS_RETENTION_ENABLED=false` (chart value `intake.chunkRetention`) stops it.
- **Gentle.** Every 5 minutes it reads at most 5 parts of 8 MB, with a 5 second statement timeout.
- **Totals only.** `omi_go_batch_chunk_retention_rows_total{outcome="eligible"}`, `omi_go_batch_chunk_retention_walks_total` and one log line per walk. None names an owner, a session or an object.
- **Deleting is a command.** `workerd session-chunks-retention --execute` deletes in bounded batches, skips locked rows and checks each row again under its lock. Without `--execute` it only counts. The hold on production deletes of December 25, 2026 still applies to it.

Deletion makes space reusable. It does not shrink the files: that needs a separate table rebuild.

## Verification

`go test ./internal/adapters/sessionstore -run 'Retention|Prun'` and `go test ./cmd/workerd -run 'ChunkRetention|ChunkCounter|ChunkPrune'` against Postgres 16.
