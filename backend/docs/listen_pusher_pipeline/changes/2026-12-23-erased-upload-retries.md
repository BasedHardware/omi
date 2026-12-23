# Stop repeat uploads of erased batch audio

Conversation purge can remove the intake and jobs while leaving the upload
receipt behind. On a repeat Python `batch_v1` upload with no intake, the
[sync service](../batch-pipeline.md#paid-quarantine-recovery-request-lifetime)
returns `409 sync_batch_privacy_blocked` if any listed unit has an erased result
for the same owner and the segment ID derived from the content ID and unit index.
The phone stops polling and keeps its local file.

All other cases, including a failed lookup, keep `409 sync_content_in_progress`
and the original job ID. A completed receipt alone cannot prove the audio survived.
Neither response acknowledges the audio or starts transcription again.
This ships with the sync service, without a flag or a change to purge or polling.

`omi_batch_orphaned_receipts_total` counts repeat uploads by outcome. Only
`erased` stops retries. The other outcomes are `completed`, `unconfirmed`,
`invalid_route` and `read_error`. After rollout, compare the `job_sha256`
values in `event=batch_orphaned_receipt outcome=erased` logs with SHA-256 hashes
of job IDs from the next day's 404 polls on `GET /v2/sync-local-files/{job_id}`.
The intersection should be empty.
