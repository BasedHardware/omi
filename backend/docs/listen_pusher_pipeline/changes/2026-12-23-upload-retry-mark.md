# Temporary upload refusals stay temporary on released phones

SCA-10562. Released apps stop sending a file for good when a 503 arrives 72 hours or
more after that file's first 503. They keep retrying, once a day, only when the
top-level body code is `record_capture_pending` and the answer carries
`X-Omi-Record-Retry: missing-jobs-v1`. Only the waiting-for-jobs answer sent it.

Every final 503 on `POST /v2/sync-local-files` and `POST /v2/capture-receipts/upload`
now follows these rules, including those the app-level busy handlers build:

| 503 | Client | Answer |
| --- | --- | --- |
| Already `record_capture_pending` | Any | Same answer plus the header |
| Any other | Affected build, with a file 71 hours old or older | The converted answer below |
| Any other | Affected build, fresh files only | Unchanged |
| Any other | Other, unknown or missing build | Unchanged |

Permanent answers such as 409 and 410 are never changed.

## The converted answer

- **Affected builds:** `AFFECTED_BUILDS` in `utils/sync/upload_retry_mark.py`. iOS from
  1898 and Android from 1901, read from `X-App-Platform` and `X-App-Build`. Close each
  range at the last build without the app fix (SCA-10563).
- **Age:** from the capture time in the uploaded file name. A future time, an unreadable
  time or no name cannot prove a recent file, so it counts as old. One old file is enough.
- **Headers:** the original ones, with the same `Retry-After`, plus
  `X-Omi-Record-Retry: missing-jobs-v1` and without `X-Omi-Rate-Limit-Reason`. The app
  reads that reason before the body code and would still stop the file.
- **Body:** `code` is `record_capture_pending`, `detail` is the original text, and
  `retry_after_seconds` is the larger of `Retry-After` and 3600.

The code switches off the phone's account-wide pause, which is why fresh files keep the
original answer. An old file refused for the first time today is not on the daily retry
yet. The one-hour minimum paces it; otherwise a phone with many old recordings would
send them all again within a minute.

## Metadata probe

Released apps ignore the header on `PUT /v2/sync-local-files`. The probe therefore
answers 204 for a file that counts as old, and the upload itself gets the answer above.
This replaces a metadata check with an upload for those files.

## Not covered

Platform, load balancer and proxy 503s never reach this code. The app fix covers them.
The Go upload service needs the same rule before it answers phones.

## Switch and metrics

`SYNC_UPLOAD_RETRY_MARK_ENABLED` defaults on. `false` restores every previous answer.
`omi_sync_upload_retry_mark_total{method,outcome,client,reason}` counts:

- `marked`: a recording wait with the header
- `converted`: rewritten for an affected build
- `recent`: left alone for an affected build because every file is fresh
- `plain`: left alone. For an affected build this appears only with the switch off
- `probe_to_upload`: a probe answered 204

`omi_sync_upload_responses_total` still names the original reason and branch.
[Table-driven tests](../../../tests/unit/test_upload_retry_mark.py) cover each answer.
