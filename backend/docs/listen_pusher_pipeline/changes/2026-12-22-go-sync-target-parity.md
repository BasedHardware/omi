# Go accepts uploads into conversations an earlier sync upload marked

`batch_sync_v1` on a conversation records that an earlier upload named it while Python served the owner.
[Record admission](../record-admission.md#durable-live-and-desktop-record-admission-dark) treated the marker as
a reason to refuse the next upload once the owner moved to Go, unless the upload was also fresh, in a supported
language and free of progress flags. The same conversation without the marker had none of those checks.

For an owner already on Go, the marker, lane, language and progress flags no longer refuse an upload. These still do:

- a deleted, merged or discarded conversation, cloud sync turned off, custom speech-to-text or a held Record WAL;
- a different source, device, recording session or lock state, or any unit outside the conversation's time;
- desktop replacement, an end checkpoint, a repair, or an isolated or untrusted capture clock.

The recheck after decoding still reads the pin, the content ledger, privacy and the conversation. A file Python or
Go already accepted returns its job's status instead of a Record wait. A file whose audio is already covered gets the
ordinary covered answer. Python-pinned owners are unchanged, so this never starts a first move to Go.

Every upload still kept out is counted in `omi_batch_pipeline_go_target_refusals_total{cause}` and logged as
`event=go_target_refused cause=...`, with a fixed cause and no identifiers. That covers both answers the phone can
get, `go_record_target` and the Record handler's `owner_context_mismatch`. The phone keeps a refused file.

Kill switch: `GO_BATCH_RECORD_WAL_ROUTE=narrow` restores the earlier refusals and keeps the rest of the route on;
`on`, the production value, includes this change, and `off` still stops the whole route. Uploads Go already accepted
keep their receipts either way. Tests: `backend/tests/unit/test_go_sync_target_parity.py`.
