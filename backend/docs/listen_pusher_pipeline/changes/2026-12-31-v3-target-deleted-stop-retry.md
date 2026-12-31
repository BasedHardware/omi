# Stop retrying confirmed-deleted v3 projection targets

- **Date:** 2026-12-31
- **Area:** Conversations v3 projection commit & visibility (`backend/database/conversations_v3.py`, `backend/utils/conversations/v3/policy.py`, `backend/utils/conversations/v3/visibility.py`, `backend/utils/conversations/v3/metrics.py`)

## Summary

Ends infinite `target_deleted` retry loops when a derived v3 target card is confirmed deleted while its source recording still carries `v3_pending=True`:

1. **Terminal-deletion criteria (`policy.confirmed_target_deleted`):** treats a target as terminally deleted only when either its tombstone exists or its document has `deleted=True`, AND neither document nor marker carries a merge/transfer redirect (`sync_merged_into`, `kept_by_merge`, `v3_claims_transferred_to`). Redirected or discarded targets keep raising `target_exists`/`target_deleted` retries unchanged.
2. **Omission & custody preservation (`conversations_v3.commit_projection`):** on final builder passes with `clear_pending=True`, confirmed-deleted targets are omitted from the committed batch instead of raising `target_deleted`, recorded in `v3_target_deleted` on the pending source recording, and counted once per committed window via `omi_conversations_v3_set_aside_total{reason="target_deleted",outcome="terminal"}`. Source recording custody (`claims`, `v3_audio_purge_pending` preservation) is kept intact so living windows and audio purge obligations are never dropped prematurely.
3. **Surviving short-card visibility recalculation (`visibility.reproject_after_omission`):** if a planned short card was marked `home_hidden=True` solely because of a planned full card (`hide_short_beside`) that is omitted due to deletion, its visibility is recalculated against the surviving cards and re-prepared before commit (or raises `source_changed` if an earlier batch already wrote it).

## Rollout / reversibility

- Safe to roll forward or revert without schema changes or data backfill. Reverting restores prior `target_deleted` conflict behavior while leaving already-recorded `v3_target_deleted` metadata harmless.

## Verification

- `pytest -q backend/tests/unit/test_conversations_v3_deleted_source.py backend/tests/unit/test_conversations_v3_transactions.py backend/tests/unit/test_conversations_v3_head_set_aside.py backend/tests/unit/test_backend_sync_trial_telemetry.py`
- `pyright --pythonpath .venv/bin/python database/conversations_v3.py utils/conversations/v3/visibility.py` (0 errors).
