[Server-held backfill custody](../sync-and-recovery.md#server-held-backfill-custody)
adds default-off external enrollment for stored journal ranges and unspent cap
holds. Recovery previously saved a synthetic Python job ID even when an
existing Go owner returned a different handle. Recovery now checks the
committed content manifest and keeps the source through projection and debit.
The sessionstore replay and generation tests and the pendant journal Firestore
emulator suite cover lost responses, rollback, revocation and debit replay.
Conversation purge preserves the projected debit on the receipt so retries
can close journal dispatch and release cap reservations after deletion.
