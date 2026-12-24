# Offline recording boundaries in Go Batch (SCA-10804)

Time alone could join speech from different devices or make a trusted
conversation inherit a guessed clock. Workerd now checks the
[recording boundaries](../live-listen.md#offline-recording-boundaries) against
all chunks of each nearby session before choosing the nearest match. Existing
mixed recordings keep their chunks and cannot take new gap matches. Retries
keep their original binding, including after an allowance hold expires.

Deploy workerd before backend-sync. Older workers reject unknown metadata.
Roll back the edge first if needed. There is no flag or data migration.

After rollout, repeat the admission audit on new unnamed recordings. Count
sessions with multiple sources, devices, lock states or clock trust values.
For multi-piece guessed sessions also count missing or differing recovery IDs.
Expect zero in each group. Exclude pre-rollout sessions from these counts.
