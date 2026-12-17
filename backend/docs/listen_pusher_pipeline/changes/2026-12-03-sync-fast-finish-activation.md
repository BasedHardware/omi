# Fast Finish activation on Sync

SCA-4084 enables `CONVERSATIONS_V3_FAST_FINISH=on` on the production Sync
carrier. The [flag registry](../../feature-flag-registry.md) records the existing
flag contract. Backend and Integration already carry the flag.

Omi-deployer stages the Sync change. Release verifies the guard pass, 100%
traffic, #26419 ancestry and the effective flag on the serving revision before
opening the separate Sync Backfill overlay change. Pipeline anchors the 24-hour
acceptance window after all four carriers are verified.

To roll back Sync, set `CONVERSATIONS_V3_FAST_FINISH=off` explicitly in the Sync
overlay, regenerate the runtime manifest and ship the change through
omi-deployer. Verify the effective value on the serving revision after promotion.
