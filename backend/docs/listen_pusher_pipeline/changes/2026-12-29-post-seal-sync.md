# Post-seal session hints on mobile sync

A phone can keep sending a finished session ID after the live connection closes. The old recording
can never prove coverage of this new audio. The [sync admission rule](../sync-and-recovery.md#sync-admission-no-audio-clips-and-bounded-refusals)
checks the whole upload before archiving, so the sealed record receives no new archive link or accepted
custody append. The current admission pin still selects the engine.

`SYNC_POST_SEAL_UNBIND_ENABLED` ships on. Set it to `false` on backend-sync to roll back.
`omi_sync_post_seal_unbound_total{engine}` counts routing decisions. Check the separate upload
response metric for the final answer. [Multipart regressions](../../../tests/unit/test_sync_post_seal.py)
cover both filename-only and query-bound uploads.
