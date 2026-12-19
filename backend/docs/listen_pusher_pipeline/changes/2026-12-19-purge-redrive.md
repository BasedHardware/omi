# Conversation purge redrive

[PR #29260](https://github.com/BasedHardware/omi/pull/29260) fences recreated
obligations using Firestore update time during dispatch and follower sealing.
Typed throttles can hand off after a durable checkpoint. A reserved task name
requires another queue probe. Task payloads and deletion eligibility stay
unchanged. Coalescing stays off.

The [rollback runbook](../../runbooks/conversation-purge-coalescing.md#roll-back-purge-retries-without-losing-the-generation-fence)
pins the retry-disabled source and the mixed-version emulator proof. Require
a qualified retained image before release.
