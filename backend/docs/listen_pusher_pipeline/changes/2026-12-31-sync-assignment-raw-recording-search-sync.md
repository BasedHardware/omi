# Sync assignment skips search convergence for raw recordings

Sync assignment checks each committed survivor, including size rollovers, using rows already read by the transaction. A new raw recording or an append that stays raw skips search convergence. Both recording and terminal-no-derived-effects markers must be true. Rows with `private` or `e2ee` protection keep the existing search path. Superseded, backfill, derived, pre-pairing quarantined, duplicate and deleted rows also keep it, as do transitions into recording.

The first-party search writer never indexes `recording=True` rows because `_searchable` excludes them. A read-only production check of `based-hardware` on 2026-12-29 found zero active functions, zero Eventarc triggers and zero invocations for the legacy Firebase Typesense extension. Over 24 hours, 0 of 608,318 `reason="recording"` deletes matched an indexed document. Recheck this assumption if another search writer is enabled.

Immediate and deferred assignments still invalidate people stats and delete merged donors. A skipped survivor leaves previously queued work intact. Quiet checks and finalization are unchanged.

No flag or wire change. Revert the commit to restore convergence for every survivor. See `tests/unit/test_sync_assignment_raw_recording_search_sync.py`.
