# Open server-batch archive rechecks

The Python finalization task acknowledges an open server-batch archive with
HTTP 200 `deferred` and releases its durable lease without using a processing
attempt. Reconciliation can redispatch after 10 seconds during the first
10 minutes of waiting, and after one minute thereafter (hourly after the first
hour since `2026-12-13-finalization-open-archive-hourly-recheck.md`). A late receipt or
archive close can take the normal finalization path on the next delivery.
An open archive alone cannot start a new processing budget or dead-letter the
conversation.

This uses the existing archive-wait state and introduces no flag. The Go
worker already treats an open archive as retryable. This change is specific to
the Python Cloud Tasks acknowledgment and reconciliation path.

Regression coverage in `test_user_finish_first_archive_window.py` checks both
receipt states after the fast recheck window and drives replay after a late
audio commit. Production verification requires a backend-sync route-health
read after [PR #28445](https://github.com/BasedHardware/omi/pull/28445) is serving.
