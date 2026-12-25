[Gap repair](../sync-and-recovery.md#pendant-gap-repair) publishes a regional route only after both
immutable objects exist and privacy and recording state pass again. A failed publish leaves a cleanup job
for that unpublished pair only. The purge worker waits for recording closure or the 24-hour pass
and preserves published audio. This change enables no accounts. See `test_pendant_journal_gaps.py`.
