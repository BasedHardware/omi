# Recording status in Activity and Home

[Recording shadow](../conversation-lifecycle.md#recording-shadow), Activity reads and owner retry
are disabled in deployment configuration. [PR #31531](https://github.com/BasedHardware/omi/pull/31531)
keeps the pipeline ledger, its routes, monitoring, indexes and retention policy in place
through the 1%, 25% and 100% cohorts. Retirement is separate work after 24 hours at 100%.

## Recording reads and owner retry

Deployments pin `GO_RECORDING_STATE_READS` and `GO_OWNER_RETRY` to `false`. Both default on
in code. With reads enabled, Activity and Home use the published `go_recording_state` on
the conversation. Failed recordings stay in Activity and are excluded from Home.
Turning reads off restores the existing projections. The pipeline ledger continues to
receive writes in both modes, including summary and discard receipts.

Workerd mounts the authenticated `POST /internal/batch/session-retry` route only when
owner retry is enabled and manual migrations 028 and 029 are installed. A missing 029
does not block a dark install. Repeating a pending request does not spend another retry.
Each recording permits two retries, subject to the shared rolling 24-hour audio budget
`GO_OWNER_RETRY_DAILY_HOURS` (default 1). Disable owner retry to stop new requests.
