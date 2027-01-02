# Bound archive cleanup and audio reads

[Archive cleanup](../sync-and-recovery.md#archive-link-cleanup) now lists each named receipt path across generations.
Only receipts without paths scan both owner prefixes. Playback tries listed formats in priority order.
Chunk retries compare the stored plaintext digest when available and read legacy payloads when it is missing.

Merged WAVs use one metadata read and stamp their three-day expiry as GCS custom time.
Rebuilds attempt to remove only the expired generation. No flag or client contract changes.

Coverage includes [receipt erasure](../../../tests/unit/test_delete_unlinked_upload_archives.py),
[WAV expiry and reads](../../../tests/unit/test_storage_churn_fixes.py) and
[batch collisions](../../../tests/unit/test_batch_upload_storage.py).
