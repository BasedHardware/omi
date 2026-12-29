## Sync refusal records

Designed POST upload waits now emit a single JSON stdout event so text sampling cannot discard the trace used by the guard. The [sync contract](../sync-and-recovery.md) and client responses are unchanged. Roll out the compatible reader first. It reconciles both legacy formats and scores raw errors on both sides during the transition. No flag changes.

See `tests/unit/test_guard_eval_designed_refusals.py` and `tests/unit/test_sync_designed_refusal_record.py`.
