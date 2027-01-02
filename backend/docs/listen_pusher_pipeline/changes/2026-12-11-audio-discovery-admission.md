# Audio discovery and record admission telemetry

[Sync storage round trips](../sync-and-recovery.md#sync-storage-round-trips) now request a field projection for chunk, raw media and custody manifest listings. Set `PRIVATE_SYNC_LIST_FIELDS_ENABLED=false` to restore full responses. Pagination, checksums, capture clocks and custom metadata are unchanged. Holds and erasure use separate scans.

`omi_batch_record_admission_attempts_total{stage,outcome,reason}` counts each claimed drain attempt once. An advanced row may have been admitted by a peer. A deferred poll is separate from a retry or a committed barrier expiry. Claim misses do not count. See `test_gcs_wave1_reads.py` and `test_record_admission_attempts.py`.
