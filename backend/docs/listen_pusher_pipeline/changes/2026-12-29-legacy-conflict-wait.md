# Pace Record conflicts on older phones

SCA-11656. Both multipart upload POSTs follow [Record admission](../record-admission.md).
A repeated session ID bound to a different conversation cannot correct the binding.
Older phones treat the 409 as an unexpected failure. A 400 would eventually exhaust
automatic retries and a 413 would stop them immediately.

The handler adapts only a final 409 marked internally as `record_capture_conflict`.
It preserves the original reason and branch for metrics, including early refusals.
A 503 with that reason is a designed recording wait. Compare both statuses together
in `omi_sync_upload_responses_total`, along with accepted uploads. A lower 409
share alone cannot establish recovery.

The allowlist covers tagged builds with the scoped wait in
`app/lib/services/wals/sync_upload_gate.dart` and a 1,800 second maximum in
`recording_wait_deferrals.dart`. Android 1877-r5 treats 409 as unexpected, but
1877-r6 already defers it for a day. Both send build 1877, so both keep 409.
Changing that cohort would shorten the patched client's wait. Daily retry is also
present in iOS 1898-r1. Unknown clients keep the original response.

Set `SYNC_LEGACY_CONFLICT_WAIT_ENABLED=false` on backend-sync to restore 409.
Exercise both routes and rollback with `tests/unit/test_early_session_conflict.py`
filtered to `legacy or daily_retry`.
