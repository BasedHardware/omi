# Keep staged live fragments under a legal hold

Live sealing commits first and then erases the staged fragments and unused compositions. Those deletes did not check
for a hold. Each one now takes the [background cleanup gate](2026-12-24-background-erase-gate.md), which checks the
hold and never refuses the owner's live audio. If any delete is refused, the row keeps `staging_cleanup` and the
existing sweep tries again; unused compositions are part of the same step now.

One row gets at most 60 seconds per sweep, so slow storage for one row does not delay the rows after it.
`omi_held_content_staging_cleanup_deferred_total{reason}` counts each cleanup that stopped early.

Covered by `test_cap_publication_retry.py`.
