[Server-held backfill custody](../sync-and-recovery.md#server-held-backfill-custody)
adds default-off external enrollment for stored journal ranges and unspent cap
holds. Recovery previously saved a synthetic Python job ID even when an
existing Go owner returned a different handle. Recovery now checks the
committed content manifest and keeps the source through projection and debit.
The sessionstore replay and generation tests and the pendant journal Firestore
emulator suite cover lost responses, rollback, revocation and debit replay.
Conversation purge preserves the projected debit on the receipt so retries
can close journal dispatch and release cap reservations after deletion.

## Enrollment and settlement

Only `GO_BATCH_BACKFILL_ROUTE=on` enrolls stored journals and unspent holds in the external cohort; existing Go pins still route holds. Keep receipt settlement active after rollback so projected speech is debited once and reservations are released. For Go session uploads, `POST /v2/sync-local-files/receipts/wait` preserves workerd's optional `speech_seconds` (including zero on terminal receipts) and omits it when workerd omits it.

Install sessionstore migrations 016 and 017 and upgrade workerd before enrollment. The edge registers possible staging inputs in the same erasable batch bucket and bounds submission by the reader and work leases. Production workerd verifies `journal_bucket`, transient `journal_claim` and per-chunk `journal_generation`. Separate sessions recheck generation at dispatch and publication.

Owner-authenticated `GET /internal/batch/session-backfill/{content}` reads the committed manifest by work ID or hold hash. Only the inserting hold owns the debit via `hold_content`, `hold_period` and optional `hold_release` (trial or conversion). Full projection for the matching handle permits atomic debit and reservation release before erasure.

The inserting journal work owns projected speech via `journal_content`. Its dispatch polls for `journal_seconds` until every chunk projects or fails. The work ledger commits hourly and monthly usage once, then retries fair-use by work ID before removing the dispatch.

Turn the flag off to stop enrollment and journal submissions. Keep receipt and generation checks for settlement. Missing or partial results retain audio. Conversation purge stores projected seconds on the committed receipt before deleting each chunk. A cancelled receipt returns `purge_terminal` once every remaining chunk has projected or failed. Journal dispatch then settles projected usage and closes. Holds release their reservation and charge only projected speech in the original period. Erase fully projected audio and retain incomplete audio without re-admitting it. Account deletion removes receipts and still fences usage publication.
