# Go-queue handles in `DELETE /v2/sync-local-files/{job_id}`

The [upload delete route](../sync-and-recovery.md#offline-upload-status-ownership) now also takes the handles
that workerd issues. The backend keeps its existing account gate and legal-hold check, then asks workerd's
`POST /internal/batch/session-cancel`. The answers are the ones the route already had. A missing answer from
workerd is 503 `sync_job_cancel_unavailable`, and the phone asks again.

Workerd stops the upload and publication in one transaction and leaves the staged copy to its existing cleanup.
The rules and their tests are in the [workerd README](../../../../backend-go/cmd/workerd/README.md#deleting-an-upload).

Rollout: `SYNC_JOB_OWNER_CANCEL_ENABLED` switches the whole route, as before. There is no schema change. The
backend can go out before workerd: until workerd has the route the answer is 503. Compare
`omi_sync_owner_cancel_total{queue="go"}` by outcome for an hour and a day after the release.
