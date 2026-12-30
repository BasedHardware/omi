# Segment upload session IDs

Both [segment upload routes](../sync-and-recovery.md#segment-upload-processing-shape)
reject session IDs containing `/` during request validation. Firestore previously
interpreted these IDs as paths during deletion checks. Retry keys and deletion
checks for valid IDs are unchanged. This ships with the backend without a flag.

See `test_dev_from_segments_rejects_session_paths_before_ingestion` in
`backend/tests/unit/test_developer_from_segments_idempotency.py`.
