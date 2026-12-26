[Gap repair](../sync-and-recovery.md#pendant-gap-repair) publishes a regional route only after both
immutable objects exist and privacy and recording state pass again. A failed publish leaves a cleanup job
for that unpublished pair only. The first purge pass after one hour preserves the pair only for
an open recording with explicit recording consent and cloud sync enabled on the account.
An absent account setting defaults to enabled. Explicit revocation on either erases the pair. The 24-hour
pass removes remaining unpublished pairs. Both passes preserve published audio. This change enables
no accounts. See `test_pendant_journal_gaps.py` and `test_pendant_journal_playback.py`.
