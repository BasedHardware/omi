# Sync recovery after external Go Batch rollback

SCA-9436. A Python admission aborted by the owner fence used to return a 30-second
retry even after restoring Python ownership. Sync now makes at most two seal
calls per handback attempt. Each nonempty page commits receipts and the cursor
together. Only an empty page after drain can release the fence. A completed
handback rechecks the content ledger for a Go handle or cancellation, then
retries only an aborted admission once with the already staged audio. A new
Go pin still stops Python. No flags or wire contracts change.

On `omi_sync_upload_responses_total` filter to `/v2/sync-local-files`, status
`503` and reason `sync_batch_unavailable`. Group by `branch`. The router's
record snapshot is `go_record_snapshot`, the authorized record target is
`go_record_target`, and repair or coalesced input is `go_unsupported_target`.
The [Go wire](../../../../backend-go/docs/contracts/batch-go-wire.md) cannot represent
a record WAL as ordinary chunks. The phone retains those bytes.

During rollback, `go_epoch_draining` means workerd still has unsettled work.
`go_receipt_page` means the two calls returned receipts and the next retry
resumes from the durable cursor. Check `go_handback_unavailable` and
`go_pin_changed` separately. The existing handback counter still reports
one pending or complete result per attempt. See the regression cases in
`test_batch_pipeline_intake.py` and `test_batch_go_engine_emulator.py`.
