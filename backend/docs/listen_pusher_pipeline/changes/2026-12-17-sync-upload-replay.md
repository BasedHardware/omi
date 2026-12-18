# Targetless WAL replay

[Receipt lookup](../sync-and-recovery.md#targetless-wal-receipt-before-decode)
defaults off so backend-sync can deploy against older workerd. Keep the apid upload
wave at zero. Verify workerd serves [#28956](https://github.com/BasedHardware/omi/pull/28956)
and its authenticated receipt endpoint before enabling `GO_BATCH_SESSION_RECEIPT_LOOKUP=on`
on backend-sync. Verify replay on the serving revision before raising the weight.
On rollback, return to zero and keep the lookup available for retries.
