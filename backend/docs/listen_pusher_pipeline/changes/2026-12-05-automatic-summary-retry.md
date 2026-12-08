# Automatic summary retry (SCA-6950)

A conversation whose summary failed with a retryable failure now gets one automatic background retry. This
covers both legacy finalization dead letters and v3 terminal failures (attempts exhausted, processing and
outline; transcription is excluded).

- **What happens.** A failure arms a per-conversation due clock. The backend-sync Scheduler sweep
  `summary-auto-retry-sweep` (every 15 minutes) claims each due row through the existing generation-fenced
  `processing_retry_claims` lease, then runs a first-party reprocess under the 165 s reprocess budget.
- **Limits.** Each input gets one automatic attempt. Each owner gets at most 10 a day and the service at
  most 500 a day.
- **Unchanged.** The user's Retry and the reprocess contract are unchanged. There are no new wire fields.
- **Kill switch.** `SUMMARY_AUTO_RETRY_ENABLED` is on by default; set it false to stop arming and the sweep.
- **Provisioning.** The single-field collection-group index `summary_auto_retry.due_at` must be READY before
  the sweep is enabled.
- **Details.** Contract and rollback: [pending work](../../pending-work.md#automatic-summary-retry-sca-6950).
