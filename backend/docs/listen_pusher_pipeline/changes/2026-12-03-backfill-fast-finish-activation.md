# Fast Finish activation on Sync Backfill

SCA-4084 enables Fast Finish on production Sync Backfill after Release verified
Sync revision `backend-sync-p9977638-30019` at 100% with the flag on, #26419
ancestry, and omi-deployer guard PASS.

Omi-deployer stages the overlay. Pipeline starts the all-four-carrier
acceptance window after Release verifies the serving flag on Backfill and
confirms the other three carriers still qualify.

To roll back Backfill, set its flag explicitly to `off` in the production
overlay, regenerate the runtime manifest, and ship via omi-deployer. Verify
the effective flag on the serving revision.
