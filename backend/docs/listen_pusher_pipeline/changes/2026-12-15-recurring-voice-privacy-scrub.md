# Recurring voice privacy scrub

Private-cloud sync writes now return after consent commits. A scheduled
cleanup resumes transcript scans without delaying opt-out. See the
[privacy scrub contract](../speakers.md#recurring-voice-privacy-scrub).

Roll out the API and `backend-sync-backfill` before reconciling
`recurring-voice-privacy-scrub` through the existing production Scheduler workflow.
The same job retires pre-marker empty indexes in bounded batches. New writers
store null for a cleared index. No separate backfill is required.
Verify the serving revision and a successful authorized toggle with trace-correlated
phase logs, request status and latency, and confirmation that consent applied.
For rollback, revert the change and reconcile Scheduler against the reverted
manifest. Use `PRIVACY_SCRUB_BUDGET_SECONDS=0` on both services only after
the scheduled job has retired all legacy empty maps.

[Implementation and verification](https://github.com/BasedHardware/omi/pull/26359)
