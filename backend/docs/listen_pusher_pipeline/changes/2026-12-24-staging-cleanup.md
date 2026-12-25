# Staged live fragments use the shared background erase

Live sealing commits first and then erases the staged fragments and unused compositions. Each erase takes the
[background cleanup gate](2026-12-24-background-erase-gate.md), which checks the account hold and never refuses the
owner's live audio. If any delete is refused or a check gives no answer, the row keeps `staging_cleanup` and the
existing sweep tries again; unused compositions are part of the same step.

One row gets at most 60 seconds per sweep and 8 seconds while a recording waits, counting every request it sends. A
sweep reads 50 rows, spends about 300 seconds on them at most and goes on from there next time. It asks once per
account on hold.
`omi_held_content_staging_cleanup_deferred_total{reason}` counts each cleanup that stopped early.

Covered by `test_cap_publication_retry.py`.
