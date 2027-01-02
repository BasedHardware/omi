# Sync upload failure diagnostics

The Python upload handler adds the deepest backend module, function and line to
`event=sync_ingest outcome=failed` as `operation`. Match the line to the serving
revision. For failures inside `run_blocking`, `elapsed_ms` includes executor queue
time and the callable. Other failures use elapsed time since custody intake began.
Neither measure isolates Firestore server latency.

The original diagnostics shipped without a flag and preserved HTTP 500.
The [SCA-11412 follow-up](2027-01-02-sync-owner-pin-retry.md) changes
[sync admission](../sync-and-recovery.md#sync-admission-no-audio-clips-and-bounded-refusals)
for an unreadable Step 0 or in-bucket owner pin to HTTP 503
`sync_batch_unavailable` with `Retry-After: 30` and marker `go_pin_unavailable`,
matching `record_upload_pin`. The app defers this unscoped retry for 30 seconds
and counts the former 500 as a server failure (`sync_upload_gate.dart:620`).
The routing fence and local audio retention are unchanged.

## SCA-11410 burst investigation

The cause of the 18:00 UTC bursts remains undetermined. On December 24–26,
2026, per-minute counts of sync ingest timeouts tracked database-wide Firestore
`BatchGetDocuments` deadline errors in the 1.5–2 second latency buckets. The
correlations for the three hours were 0.91, 0.97 and 0.94, respectively.
Traffic, CPU utilization and transaction aborts rose inconsistently, and no
scheduled job explained all three bursts.

The two-second `owner_pin` read is the leading candidate. Historical logs
cannot tie individual failures to that read. The diagnostics alone do not
fix the bursts. Omi Control Hermes owns SCA-11412 to confirm the
failing operation after rollout, identify the trigger and address it.
