# Deleted capture retries

A phone can resend the same recording under a new key, without its original
target. A deletion can also commit after upload and before recognition ends.
[Sync and recovery](../sync-and-recovery.md#deleted-capture-retries) checks both
boundaries. This change leaves stored audio, retention and export rules alone.

## Control

Go and Python read `rollout_cohorts/_ramp_capture_deletion_fence` with integer
`schema_version` 1 and `mode` set to `off`, `shadow` or `on`. Refresh a valid setting after
30 seconds. Keep the last good setting after a failed read and retry after
two seconds. With no valid setting, failures default to off. Go counts failed
refreshes in `omi_capture_deletion_control_failures_total` and Python records
them under stage `control`. An absent document normally means off.

Apply and verify both sessionprivacy columns **before starting this build**,
including when off. The automatic additive installer skips privacy migrations.
Check the full migration Job and preflight for both columns. Keep the control
off for 24 hours while comparing 409s, 503s and latency. Observe shadow for
24 hours. Before enforcement, set `CAPTURE_DELETION_REQUIRE_CONTROL=true`
explicitly on both services. In that phase a missing document counts as a
failed read and a cold failure defers admission. A valid explicit `off` still
rolls back enforcement. Enabling enforcement needs separate approval.

Shadow counts decisions and preserves the existing response. Go exposes
`omi_capture_deletion_wait_total` and Python exposes `omi_capture_deletion_checks_total`.
Counts include retries and multiple stages. They cannot measure unique recordings
or establish that a user saw previously deleted text.

## Enforcement

Check positive overlap within one owner. Touching endpoints alone are safe.
Go checks purges and sessions including formerly targeted neighbours. A closed
purge may have trimmed endpoints. When the original bounds are uncertain, keep
the wider range. Hold the privacy lock through publication and read deletion
markers inside the Firestore transaction. Follow merge redirects through the
survivor. A broken chain or a marker anywhere on that chain blocks publication.

Python checks the upload bundle before dispatch and reads assignment day buckets
again in the assignment transaction. Enforcement spools up to 128 units and
256 MiB per bundle. A held source also needs consistent target, recording
lineage and bounds before either batch or legacy recognition. Ambiguous or
shared sources stay held. Check for an earlier handoff before refunding a reservation. If that
check fails the queue waits. Otherwise skip this source and continue.

An ambiguous upload or receipt lookup returns HTTP 503 with
`sync_capture_deletion_pending`. Keep the original and retry. A wait discovered
after admission prevents publication and reports `capture_deletion_pending`.
Existing final decisions for proven deletions still apply. The guard cannot
recall a receipt already sent. It never authorizes erasure.

When both identity and the indexed interval are missing, or clocks shift the
whole recording outside the stored interval, the server may miss a replay.
There is no durable audio-only fingerprint across these paths. Test evidence
lives in `backend-go/cmd/workerd/session_capture_fence_test.go` and
`backend/tests/unit/test_capture_deletion_fence.py`.
