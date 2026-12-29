# A restored account gets its waiting transcription back

Taking an account deletion back now restarts the transcription units that the pending deletion had ended, and wakes
the vendor units whose wake rows it had closed. The rules are in the
[grace period runbook](../../runbooks/account-deletion-grace-period.md#what-a-restore-restarts).

- `quarantine_fenced` writes `privacy_blocked_reason` in both job stores, so a later reader knows what ended the
  unit. A partial recording counts a unit fenced for `conversation_deleted` as finished and does not plan it again.
- The restore puts its restart mark on the deletion marker in the same transaction. The deletion reconciler, which
  already runs every five minutes, finishes a restart that a crash interrupted.
- Restarted units keep their recorded time, join the age class of that time and are judged by the allowance as it is
  now. A vendor call that was under way when the fence ended a unit is settled by its own token first.
- A vendor unit goes on whatever closed its wake row at the privacy fence, if every check passes now: the row does not
  say what it was.
- A unit stays closed when nothing says when it was recorded: neither a deletion by hand nor a second text can be
  ruled out for it. A row from before `capture_clock_reset` can prove its time by its anchor. Only a vendor call that
  its stage still waits for goes on without that.

There is no flag, new index or migration. Rolling back stops new restarts and leaves the marks, which only this code
reads. Tests: `tests/integration/test_deletion_restart_emulator.py`, `tests/unit/test_batch_pipeline_recovery_fence.py`
and `tests/services/users/test_account_deletion.py`.
