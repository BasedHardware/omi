# Locate a failed live audio write

Python Listen logs the first waiting stage and the stage that causes intake to close.
A deferred failure can close the connection even after another attempt has succeeded.

- `projection_due` means the playback repair marker could not be written.
- `batch_metadata` means recording metadata could not be updated. A negative result
  is `batch_refused`. A conflicting receipt on a finalized recording is `receipt_mismatch`.
- `client_receipt` covers preparation or enqueueing of a client receipt.
- `merge_check` and `storage` precede completion of this attempt's storage step.
- `first_frame_refused` and `already_ended` are immediate intake failures.

The expiry summary retains the loss counts and seconds and drops the owner field.
No new identifiers, retries, acknowledgement rules, storage calls or deployment flags.
A stored but unsettled pack alone cannot establish whether the recording plays.

[Custody contract](../../runbooks/audio-durable-outbox.md)
