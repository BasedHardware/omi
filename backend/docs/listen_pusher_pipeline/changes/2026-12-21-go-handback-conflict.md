# Distinguish Go Batch handback conflicts

SCA-7612 adds one Python warning per `custody_conflict` counter increment.
Filter for `event=go_custody_conflict` and group by Cloud Run service, revision
and `cause` on backend-sync and backend-integration. Compare the same time
window with `omi_batch_rollout_failures_total{engine="python",reason="custody_conflict"}`.

The fixed causes are `epoch_changed`, `outside_external_custody` and
`durable_receipt_conflict`. Unrecognized messages produce `unknown`.
Retries can count more than once. No owner identifiers, receipt details or
exception messages are logged. The handback fence, retry response and
rollout controls are unchanged.
