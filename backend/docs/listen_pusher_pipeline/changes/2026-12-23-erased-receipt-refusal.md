# Repeat uploads of a deleted recording stop looping

Deleting a conversation erases its batch jobs and the upload record, but the upload receipt in `sync_content_ledger` stays. `POST /v2/sync-local-files` then answered 409 `sync_content_in_progress` with the dead job id. The phone polled it, got 404 and uploaded again, without end (SCA-10632).

`utils/batch_pipeline/erased_receipt.py` now looks at what remains when a batch receipt's upload record is missing:

| `omi_batch_orphaned_receipts_total{outcome}` | What remains | Answer |
|---|---|---|
| `erased` | A unit made from these exact bytes carries this owner's `erased` marker, which only a conversation purge writes | 409 `sync_batch_privacy_blocked`, `branch="conversation_deleted"` |
| `completed` | A completed receipt, no marker | unchanged |
| `upload_record_missing` | A job, but no upload record | unchanged |
| `no_jobs` | Neither a job nor a marker | unchanged |
| `read_failed` | The check could not read | unchanged |
| `changed` | The receipt or upload record changed since the status read | unchanged |

- The refusal holds whichever conversation the upload names, so deleted audio is never admitted again.
- Released apps park the file on that code: they keep it and stop uploading it.
- A completed receipt is counted, not acknowledged. iOS 1898 and Android 1901 may later delete a file after a completed answer, and the server cannot prove it holds that audio.
- Server-held audio that gets this answer stays held.

The purge itself is unchanged. Tests: `tests/unit/test_batch_erased_receipt.py`.
