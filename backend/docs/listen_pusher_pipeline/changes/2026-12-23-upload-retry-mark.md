# Temporary recording refusals stay temporary on released phones

SCA-10562. Released apps stop sending a file for good when a 503 arrives 72 hours or
more after that file's first 503. They keep retrying, once a day, only when the
top-level body code is `record_capture_pending` and the answer carries
`X-Omi-Record-Retry: missing-jobs-v1`. Only the waiting-for-jobs answer sent it.

`MultipartMaxPartSizeRoute` now adds the header to every final 503
`record_capture_pending` on `/v2/sync-local-files` and `/v2/capture-receipts/upload`.
Status, body, `Retry-After`, designed-refusal records and upload decisions do not
change. The app reads the header only once the 72 hours have passed, and then waits 24
hours, so no phone retries sooner. Apps without the rule ignore the header.

Released apps ignore the header on the metadata probe (`PUT /v2/sync-local-files`).
The probe therefore answers 204 when a named file is 71 hours old or older, or when
its name cannot prove that it is recent. The phone then uploads on its unchanged
schedule and gets the marked answer. This replaces a metadata check with an upload
for those files.

## 503s that released apps still treat as final after 72 hours

These refuse the account or the service, not one recording. Released apps pause the
whole account on their `Retry-After`. The code `record_capture_pending` switches that
pause off, so every remaining recording would be sent into the same refusal. The
header without the code does nothing. They are unchanged:

- `backfill_capacity`: the daily limit and the capacity pause
- `sync_ledger_fence_cutover` and `allowance_unavailable`
- `sync_batch_unavailable`: intake, Go session intake, coalescing and repaired clocks
- `capture_clock_identity_required`, custody admission, finalization and paused
  retained recovery
- dependency failures: stage, authentication, deletion state, directory routing, rate
  limiter and executor saturation
- platform, load balancer and proxy 503s that never reach this route

The Go upload unit admits only requests without a query or `X-Omi-*` header, so it
never answers `record_capture_pending` to a phone. It needs no change here.

## Switch and metric

`SYNC_UPLOAD_RETRY_MARK_ENABLED` defaults on. `false` restores both previous answers.
`omi_sync_upload_retry_mark_total{method,outcome}` counts `marked`, `plain` (a 503
released apps can treat as final) and `probe_to_upload`.
[Table-driven tests](../../../tests/unit/test_upload_retry_mark.py) cover each answer
with the switch on and off.
