# Staged live fragments use the shared background erase

Live sealing commits first and then erases the staged fragments and unused compositions. Each erase takes the
[background cleanup gate](2026-12-24-background-erase-gate.md), which checks the account hold and never refuses the
owner's live audio. If any delete is refused or a check gives no answer, the row keeps `staging_cleanup` and the
existing sweep tries again; unused compositions are part of the same step.

Each cleanup call has a 60-second budget in the background and 8 seconds while a recording waits. A sweep may
call cleanup twice for a row, once while sealing and once in the cleanup phase. That phase reads up to 50 rows,
stops starting rows after 300 seconds and checks each held account once.
`omi_held_content_staging_cleanup_deferred_total{reason}` counts each cleanup that stopped early.

Covered by `test_cap_publication_retry.py`.
