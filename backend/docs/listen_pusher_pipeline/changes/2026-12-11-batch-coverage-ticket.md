# Coverage waits discovered during batch intake (SCA-3376)

With live admission off, the authorized batch snapshot can be the first lookup
to find an existing registered recording. The multipart router now counts
that owner's coverage wait and attaches the same metadata as on a direct
lookup. It uses the original authenticated upload, staged content identity,
and the live negative memo's remaining lifetime. A ticket only permits a
metadata probe. The phone retains its WAL on a 503.

The [sync admission path](../sync-and-recovery.md) still decides ownership,
privacy, and durable receipt replay before response annotation. This change
does not issue conversation retry handles from the batch path, authorize
repairs, or change admission. Both coverage rollout percentages remain zero
by default. Setting `SYNC_RECORD_COVERAGE_PRECHECK_PERCENT=0` stops ticket
issuance and use. Recovery observations keep their separate gate.

`tests/unit/test_wal_retry_precheck.py` exercises the HTTP upload through
batch intake and a subsequent metadata PUT. Compare multipart counts by
protocol with deferred probes and avoided bytes before widening exposure.
