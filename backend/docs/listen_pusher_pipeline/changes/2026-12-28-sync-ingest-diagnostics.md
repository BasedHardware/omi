# Sync upload failure diagnostics

The Python upload handler adds the deepest backend module, function and line to
`event=sync_ingest outcome=failed` as `operation`. Match the line to the serving
revision. For failures inside `run_blocking`, `elapsed_ms` includes executor queue
time and the callable. Other failures use elapsed time since custody intake began.
Neither measure isolates Firestore server latency.

This log change ships without a flag. Upload responses, retry policy and the
[sync contract](../sync-and-recovery.md) stay unchanged. The owner pin timeout
test in `tests/unit/test_mobile_standard_batch.py` checks the log and HTTP 500.

## SCA-11410 burst investigation

The cause of the 18:00 UTC bursts remains undetermined. On December 24–26,
2026, per-minute counts of sync ingest timeouts tracked database-wide Firestore
`BatchGetDocuments` deadline errors in the 1.5–2 second latency buckets. The
correlations for the three hours were 0.91, 0.97 and 0.94, respectively.
Traffic, CPU utilization and transaction aborts rose inconsistently, and no
scheduled job explained all three bursts.

The two-second `owner_pin` read is the leading candidate. Historical logs
cannot tie individual failures to that read. This PR adds diagnostics only
and does not fix the bursts. Omi Control Hermes owns SCA-11412 to confirm the
failing operation after rollout, identify the trigger and address it.
