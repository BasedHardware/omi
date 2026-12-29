Python and Go now record empty cleanup on the matching [recording session](../sync-and-recovery.md) in the removal transaction.
A reconnect alone leaves the timestamp absent. No backfill or new switch. See `tests/unit/test_recording_sessions.py` and
`TestF19EmptyCleanupRequiresClosedStorageProof`.
