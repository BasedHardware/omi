# Legacy sync transcription deleted (plan C C11, Wave A2)

Legacy sync transcription (`backend/utils/sync/pipeline.py`) is deleted. Prod has run the legacy
lane `dark` since the legacy-retire swarm, and the batch pipeline serves every sync upload.

What remains:

- `utils/sync/legacy_segment_core.py` is a frozen, verbatim copy of the 31-definition closure that
  spend-started cap-hold recovery (`utils/sync/cap_hold_recovery.py`) still runs: `process_segment`,
  speaker assignment, `_reprocess_conversation_after_update` and the stale-job finalizer that the
  `GET /v2/sync-local-files/{job_id}` status read uses. The A3 cap-hold rehome deletes it.
- `utils/sync/segment_split.py` (VAD split, temp-file cleanup), `utils/sync/upload_staging.py`
  (upload file staging, capture-time admission) and `utils/capture/frame_maps.py` (source-frame maps
  and per-interval WAV materialization) hold the class (b) helpers the batch front door and capture
  coverage use, moved verbatim.

Behaviour changes:

- `POST /v2/sync-local-files` never creates a legacy job. An upload that batch declines gets the
  existing legacy-dark fence response (ACK for content legacy already owns, else the 409
  `admission_refused` that keeps the phone's audio), in every legacy mode.
- `POST /v2/sync-jobs/run` serves only `batch_final_pass` and `sync_reprocess`. Any other task,
  including a stale legacy job, is consumed with 200 `{"status": "dropped", "reason":
  "legacy_retired"}` and counted as `omi_legacy_dark_ack_total{reason="legacy_retired"}`.
- `legacy_dark.current_mode` never serves `on`: a stored `on` and every ramp-read failure
  serve `dark` (counted as `omi_legacy_sync_mode_read_total{source="on_retired"}` or the
  failure source). Serving `on` would let the router and the final-pass shadow claim
  `legacy_final_pass_v1` owners that nothing runs. Before this change a ramp-read failure
  served `on`.
- `/v2/sync-jobs/run` keeps its preamble deadline for the batch tasks: the parse, fence
  read and cohort warm end below the route cap with a queue-owned 409 (`preamble_timeout`).
- Writing `legacy_sync=on` to `rollout_cohorts/_ramp` is no longer a rollback. Rollback is
  redeploying the previous image (see [legacy-dark runbook](../../runbooks/legacy-dark.md)).

Release check: `omi_legacy_sync_admissions_total` stays flat, `omi_legacy_dark_ack_total` shows no
5xx-adjacent growth, and `/v2/sync-jobs/run` returns no 5xx on the serving revision.
