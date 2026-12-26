# Skip re-downloading an unchanged short tail

Under the [record settlement contract](../../../utils/batch_pipeline/CONTRACT.md#record-barrier-settlement-2026-11-07)
a `record_pending` row refused as `retained capture tail not durable yet`
retries every 15 min with no TTL, and each retry re-downloaded every retained
unit. Captures older than 30 days are Coldline, billed per GB retrieved
(SCA-6215).

Admission fingerprints each object's generation, metageneration, size and span
along with both Finish clocks and the serving revision. After three consecutive
refusals with the same fingerprint, the next attempt re-refuses without
downloading. Missing versions prevent reuse. New audio, corrected metadata,
a new Finish or a new revision triggers a fresh walk. The retry cadence is
unchanged and no row is dead-lettered.
`RECORD_TAIL_REFUSAL_REUSE` defaults on; false/off/0/no walks on the next retry.
