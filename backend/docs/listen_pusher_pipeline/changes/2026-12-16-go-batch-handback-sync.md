# Sync admission refusals

After [Go Batch graduation](../../runbooks/go-batch-python-sweep-retirement.md),
a parked pin returns `go_pin_unavailable`. A concurrent Go claim that aborts
Python admission returns `go_pin_changed`. Neither changes custody.

On `omi_sync_upload_responses_total` filter to `/v2/sync-local-files`, status
`503` and reason `sync_batch_unavailable`. Group by `branch`. The router's
record snapshot is `go_record_snapshot`, the authorized record target is
`go_record_target`, and repair or coalesced input is `go_unsupported_target`.
The [Go wire](../../../../backend-go/docs/contracts/batch-go-wire.md) cannot represent
a record WAL as ordinary chunks. The phone retains those bytes.
