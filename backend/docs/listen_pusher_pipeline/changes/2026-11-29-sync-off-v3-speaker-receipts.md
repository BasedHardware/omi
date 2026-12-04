# Source recording receipts for sync-off v3 speaker evidence

Sync-off batch speaker resolution can read temporary voice centroids for a conversations-v3 row when the
projection receipts name one of its source recordings. The previous direct-receipt rule required the
receipts to name the conversation itself. See the [sync-off speaker evidence contract](../../listen_pusher_pipeline.mdx#sync-off-batch-speaker-evidence).

## Eligibility

- Trusted job admission and the complete set of projection receipts, including rollover outputs, must
  bind the unit to a single recording owned by the user. The conversation must still list that recording
  in `v3_recording_ids` when read inside the authorization transaction.
- The recording must exist, be unlocked, and have a current claim for this conversation covering the
  entire unit, including the VAD EOF allowance. An overlapping claim for another conversation, an
  overlapping deleted span, or an invalid interval makes the unit ineligible. A stored centroid pools
  clips across the unit, so it cannot be clipped to a partial claim after extraction.
- The conversation and recording must both pass the privacy guard. The artifact must match the recording,
  user, segment and privacy generation, and remain eligible under its retention deadline. The reader
  checks authorization again after artifact I/O and before speaker projection.

## Rollout

The default-on `BATCH_CONVERSATION_SPEAKERS_ENABLED` and `BATCH_SYNC_OFF_CENTROIDS_ENABLED` gates
continue to govern sync-off centroids. The existing default-on `BATCH_FINAL_PASS_V3_SOURCES_ENABLED`
switch also governs source-recording receipt eligibility for this reader. Set it to false to restore
direct-receipt eligibility here and disable v3 source receipts in the batch final pass.

## Verification

- The review ran `tests/unit/test_batch_voice_evidence.py` with 31 passing tests. Its two final-pass modules
  could not collect in that environment because `fakeredis` was missing. The affected lab run passed
  11 of 15 scenarios. Four stopped at `vad_windows` before reaching this reader.
- The reviewed implementation at `15e2219d1f` passed the GitHub backend unit suite, hermetic merge gate,
  pipeline lab scenarios and emulator proofs. [Backend units](https://github.com/BasedHardware/omi/actions/runs/46227873074) · [Hermetic gate and lab](https://github.com/BasedHardware/omi/actions/runs/46227873163) · [Emulator attempt 3](https://github.com/BasedHardware/omi/actions/runs/46227872932/attempts/3)
