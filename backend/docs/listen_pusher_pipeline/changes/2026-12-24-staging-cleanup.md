# Staged live fragments use the shared background erase

The sync sweep always uses guarded cleanup. Listen keeps its previous inline deletion path until
`CAP_HOLD_GUARDED_SYNC_READY=true` is explicitly approved after the sync rollout and drain.
See [rollout and rollback](../../runbooks/cap-hold-durability.md#staging-cleanup-rollout-and-rollback-30430).
Both modes keep the same 15-second fragments and minute grouping.

With the guard enabled, live sealing commits first and then erases the staged fragments and unused compositions. Each erase takes the
[background cleanup gate](2026-12-24-background-erase-gate.md), which checks the account hold and never refuses the
owner's live audio. If any delete is refused or a check gives no answer, the row keeps `staging_cleanup` and the
existing sweep tries again; unused compositions are part of the same step.

Each cleanup call has a 60-second budget in the background and 8 seconds while a recording waits. A sweep may
call cleanup twice for a row, once while sealing and once in the cleanup phase. That phase reads up to 50 rows,
stops starting rows after 300 seconds and checks each held account once.
`omi_held_content_staging_cleanup_deferred_total{reason}` counts each cleanup that stopped early.

Covered by `test_cap_publication_retry.py`, `test_cap_staging_resilience.py` and `test_cap_staging_rollback.py`.
