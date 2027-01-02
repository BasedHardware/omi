# Add a default-off retention pass for settled `session_chunks` rows

- **Date:** 2027-01-02
- **Area:** Go Batch session log (`backend-go/internal/adapters/sessionstore/chunk_retention.go`, `backend-go/cmd/workerd/session_chunk_retention.go`)

## Summary

Nothing deleted a `session_chunks` row except an owner's own deletion, so the table only grew. One workerd replica can now walk the table in storage order and delete rows that are old, settled and no longer needed. The [rules and what changes once a row is gone](../../../../backend-go/internal/adapters/sessionstore/README.md#chunk-retention) are in the session log's README.

- **Off by default, twice.** `GO_SESSION_CHUNKS_RETENTION_ENABLED` must be `true`, and then it only counts until `GO_SESSION_CHUNKS_RETENTION_DRY_RUN` is `false`. No chart or deployment sets either one. A malformed value, or fewer than 14 days, stops the start.
- **Bounded.** By default a pass takes 10 batches a minute. Each reads 8 MB of the table, deletes at most 500 rows in one transaction, skips locked rows and has a 5 second statement timeout.
- **Totals only.** `omi_go_batch_chunk_retention_rows_total{outcome}` and `omi_go_batch_chunk_retention_walks_total` count rows and walks. One log line per walk gives the same totals. Neither names an owner, a session or an object.

## Rollout note

Enabling it is a separate, reviewed change. The chart does not wire these settings, and the install preflight in `.github/workflows/gcp_backend.yml` refuses environment names it does not list, so both need an edit.

1. Run a dry run for one complete walk and compare `eligible` with the expected share of the table.
2. Set `GO_SESSION_CHUNKS_RETENTION_DRY_RUN=false` with the default limits. Watch replication, autovacuum and lock waits.
3. To stop, set `GO_SESSION_CHUNKS_RETENTION_ENABLED=false`. Deleted rows come back only from a database backup.

Deletion makes space reusable and stops growth. It does not shrink the files: that needs a separate table rebuild.

## Verification

`go test ./internal/adapters/sessionstore -run 'Retention|Prun'` and `go test ./cmd/workerd -run 'ChunkRetention|ChunkPruner'` against Postgres 16.
