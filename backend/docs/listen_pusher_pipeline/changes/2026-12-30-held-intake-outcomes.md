# Held audio intake refusals

Every internal batch-unavailable reason now has an explicit decision for
[server-held audio](../sync-and-recovery.md#server-held-backfill-custody).
An unusable target or prior Python job leaves the file held and lets the release
advance. Owner-wide Python refusal refunds the reservation and waits. Transient
or unrecognized answers keep the same reservation for retry.

The backend ships this change without a flag or wire change. The
[release tests](../../../tests/unit/test_held_release_intake_wait.py) check the
decision table, refunds, backoff and custody through the next handoff.
