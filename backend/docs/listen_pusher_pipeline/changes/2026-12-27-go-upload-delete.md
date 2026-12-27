# Go-queue handles in `DELETE /v2/sync-local-files/{job_id}`

The [upload delete route](../sync-and-recovery.md#offline-upload-status-ownership) now asks workerd about the
handles that workerd issues, through `POST /internal/batch/session-cancel`. The account gate and the legal-hold
check stay in front of it. `cancelled` means that no conversation has text of the upload and that its copies are
erased. Until both are proven the answer is 409 `sync_job_processing`, and the phone repeats the request. A
missing answer from workerd is 503 `sync_job_cancel_unavailable`, which it repeats too.

The rules, what ends each wait, and the tests are in the
[workerd README](../../../../backend-go/cmd/workerd/README.md#deleting-an-upload).

Rollout: `SYNC_JOB_OWNER_CANCEL_ENABLED` switches the whole route, as before. There is no schema change. The
backend can go out before workerd: until workerd has the route the answer is 503. Compare
`omi_sync_owner_cancel_total{queue="go"}` by outcome for an hour and a day after the release.
