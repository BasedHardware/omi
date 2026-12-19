# Targetless WAL replay

[Receipt lookup](#receipt-before-decode)
defaults off so backend-sync can deploy against older workerd. Keep the apid upload
wave at zero. Verify workerd serves [#28956](https://github.com/BasedHardware/omi/pull/28956)
and its authenticated receipt endpoint before enabling `GO_BATCH_SESSION_RECEIPT_LOOKUP=on`
on backend-sync. Verify replay on the serving revision before raising the weight.
On rollback, return to zero and keep the lookup available for retries.

## Receipt before decode

Only `GO_BATCH_SESSION_RECEIPT_LOOKUP=on` enables lookup. Otherwise backend-sync
decodes and admits directly. When enabled, it sends the owner proof, epoch and content
HMAC to `POST /internal/batch/session-receipt` before decoding a targetless external WAL.
Only a version 1 reply echoing both keys with a null receipt permits decode. A committed
receipt returns the original job handle. A sealed epoch or failed read is retryable.
Chunk keys use WAL capture times.
