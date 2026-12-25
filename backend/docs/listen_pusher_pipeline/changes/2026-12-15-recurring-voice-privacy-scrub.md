# Recurring voice privacy scrub

Private-cloud sync writes now return after consent commits. A scheduled
cleanup resumes transcript scans without delaying opt-out. See the
[privacy scrub contract](../speakers.md#recurring-voice-privacy-scrub).

Roll out the API and `backend-sync-backfill` before reconciling
`recurring-voice-privacy-scrub` through the existing production Scheduler workflow.
No separate backfill is required.
Verify the serving revision and a successful authorized toggle with trace-correlated
phase logs, request status and latency, and confirmation that consent applied.
For rollback, revert the change and reconcile Scheduler against the reverted
manifest. Use `PRIVACY_SCRUB_BUDGET_SECONDS=0` on both services only after
the scheduled job has retired all legacy empty maps.

## Legacy indexes and scheduled cleanup

Earlier writers stored an empty map both after successful cleanup and after
revocations that left transcript links. New writers store null when clearing
the last profile. Each scheduled tick spends up to five seconds of its 45-second
budget retiring up to 20 legacy maps under the account write fence. For owners
who still allow retention it sets the revoked-links marker for a future opt-out.
For withdrawn consent it queues one resumable scrub unless work is already
pending. A previously cleaned legacy account can therefore get one redundant
scan. A retry preserves the current cursor. The zero-budget switch also stops
legacy discovery.

The production `recurring-voice-privacy-scrub` Scheduler job invokes the
OIDC-protected sweep on `backend-sync-backfill` once a minute. A tick has a 45-second
budget. It pages past fenced owners, advances only through confirmed conversation
writes and saves the cursor only for the job it read. The Firestore deletion
fence still governs every transcript write and cursor update.

`PRIVACY_SCRUB_BUDGET_SECONDS` defaults to 15 seconds per owner's scheduled
transcript scan, excluding checkpoint time, and is capped at 41 seconds.
Setting the budget to `0` on both services restores inline cleanup and pauses
scheduled scans. Pending jobs remain retryable.

[Implementation and verification](https://github.com/BasedHardware/omi/pull/26359)
