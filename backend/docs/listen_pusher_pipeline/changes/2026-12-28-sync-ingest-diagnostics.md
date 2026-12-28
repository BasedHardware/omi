# Sync upload failure diagnostics

The Python upload handler adds the deepest backend module, function and line to
`event=sync_ingest outcome=failed` as `operation`. Match the line to the serving
revision. For failures inside `run_blocking`, `elapsed_ms` includes executor queue
time and the callable. Other failures use elapsed time since custody intake began.
Neither measure isolates Firestore server latency.

This log change ships without a flag. Upload responses, retry policy and the
[sync contract](../sync-and-recovery.md) stay unchanged. The owner pin timeout
test in `tests/unit/test_mobile_standard_batch.py` checks the log and HTTP 500.
