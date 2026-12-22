# Recover Go Batch speech after a GPU failure

SCA-10393 fixes the [upload recovery path](../sync-and-recovery.md#offline-upload-status-ownership).
Workerd uses the GPU speech measurement for vendor accounting, even when the
upload lacks vendor speech intervals. It leaves the staged generation in place
until settlement. A repeat upload can replace an old failed generation and reopen
a discarded empty session without creating another chunk.

There is no new flag or schema migration. Deploy workerd and the Go upload API
for their respective receipt lookups. Let old workers drain before evaluating.
For workerd, compare increases in `omi_fallback_total` with `component="stt_selection"`,
`from_mode="batch"` and `outcome="recovered"` by vendor against GPU failures on
`omi_go_batch_route_chunks_total`. The latter includes failures without measured
speech. To compare audio duration with Python, sum capture duration for the same
admission cohort where metadata contains `gpu_recovery_seconds`, state is
`complete` and result has words. Divide by all admitted audio seconds.
Check a previously failed upload through publication on its original handle.

The workerd tests `TestSessionGPURecovery` and `TestSessionRecoveryStops` cover
the handoffs, billing, receipt replay and empty answers. Rollback must drain
pending recovery chunks first because older workers require vendor spans.
