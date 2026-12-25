[Gap repair](../sync-and-recovery.md#pendant-gap-repair) publishes a regional route only after both
immutable objects exist and privacy and recording state pass again. A crash leaves a cleanup job
for that unpublished pair only. This change enables no accounts. See `test_pendant_journal_gaps.py`.
