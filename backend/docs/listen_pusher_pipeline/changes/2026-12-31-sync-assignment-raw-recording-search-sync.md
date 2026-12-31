# Sync assignment skips search convergence for raw recordings

Sync assignment checks each committed survivor, including size rollovers, using rows already read by the transaction. A new raw recording or an append that stays raw skips search convergence. Both recording and terminal-no-derived-effects markers must be true. Private, superseded, backfill, derived and deleted rows keep the existing search path, as do transitions into recording.

Immediate and deferred assignments still invalidate people stats and delete merged donors. A skipped survivor leaves previously queued work intact. Quiet checks and finalization are unchanged.

No flag or wire change. Revert the commit to restore convergence for every survivor. See `tests/unit/test_sync_assignment_raw_recording_search_sync.py`.
