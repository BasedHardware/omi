# Queue durable per-generation cut-purge retry on failed cut erasure

- **Date:** 2026-12-31
- **Area:** Go Batch playback audio saver & audio purge runner (`backend/utils/batch_pipeline/go_session_audio.py`, `backend/database/session_audio_purge_jobs.py`, `backend/utils/conversations/deletion_batch_purge.py`)

## Summary

Closes the follow-up finding from `#31653` when a cut (`deleted_spans` / `send_blocked_spans`) races a chunk upload on a live conversation and both inline `audio_purge.delete_generation(blob)` attempts fail (e.g. transient GCS outage or pod kill):

1. **Zero steady-state Firestore writes:** `session_audio_purge_jobs.owe_cut(uid, cid, blob)` is called **only** in the failed-erasure exception path, never when the inline generation delete succeeds.
2. **Per-generation targeted erasure on live conversations:** cut rows store `cut: {cid, bucket, name, generation}` and intentionally omit `conversation_ids` so existing prefix-purge logic never deletes other chunks of a live conversation and older runners fail closed (leaving the row owed until a new runner claims it).
3. **Layered callback injection:** `erase_cut_generation` lives in `utils/batch_pipeline/go_session_audio.py` and is injected into `session_audio_purge_jobs.run(..., erase_cut=erase_cut_generation)` from `utils/conversations/deletion_batch_purge.py:run_session_audio`, keeping storage and playback orchestration out of `database/`.
4. **Generation-guarded delete & relist:** `erase_cut_generation` validates bucket/prefix/generation, acquires `storage.audio_purge_gate(uid)`, reloads with `if_generation_match=version` (ignoring `NotFound` when already gone or replaced by a newer generation), deletes only that generation, and marks projection rebuild due only for live non-old recordings.

## Rollout / mixed-version handling

- Safe to roll in any order: an older purge runner encountering a cut row lacks `conversation_ids` and fails closed without retiring the row; once the updated runner deploys, the existing `session_audio_purge_jobs` reconciler redrives and retires the obligation.
- Reversible: removing the `owe_cut` call reverts to inline-only retry while any already-queued cut rows still drain cleanly.

## Verification

- `pytest -q backend/tests/unit/test_go_session_audio_cut_spans.py backend/tests/unit/test_go_session_audio_purge.py backend/tests/unit/test_deletion_batch_purge.py` (verifies zero cut-job writes on inline success, exact generation redrive when intact or replaced, fail-closed without `erase_cut`, and `run_session_audio` wiring).
