# Distinguish terminal Record upload conflicts

For [Record admission](../record-admission.md#durable-live-and-desktop-record-admission-dark),
group `omi_sync_upload_responses_total{status="409",reason="record_capture_conflict"}`
by `route` and `branch`. Both phone and capture-receipt uploads keep the same
terminal answer and local retention policy. Older revisions report `body_code`.

Expired waits preserve the bounded wait reason. In particular, `record_jobs_missing`
and `reservation_pending` indicate different stages of admission, while
`audio_coverage_unproven` means the server lacks proof for these bytes.
Direct refusals also distinguish `session_invalid`, `session_mismatch`,
`recovery_invalid`, `recovery_not_ready`, `handoff_conflict` and `replay_not_ready`.
The labels contain no account, device or recording identifiers.

No new flags or reads. The existing response attribution switch applies.
Reverting restores the aggregate branch. Test with
`tests/unit/test_live_upload_external_replay_tail.py` and
`tests/unit/test_sync_upload_response_attribution.py`.
