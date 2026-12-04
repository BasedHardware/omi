# Settle strict silence at sync batch intake

An intake unit with no speech spans after a complete strict local VAD scan
settles with the existing worker silence result. Intake retains the encrypted
canonical audio, skips language probes and STT dispatch for the unit, and
hands the result to ordered merge and projection. A unit with speech, an
invalid scan, or a scan that exceeds the five-second intake budget follows
ordinary admission. Other units in the same upload keep their own outcomes.

The audio artifact's existing `cleanup_after` field becomes due 24 hours
after intake acceptance. The cleanup sweep and privacy erasure use their usual
rules. This deadline is for pipeline staging. Private-cloud archives written
under the user's audio-sync setting have their own retention policy.

The switch ships on without shadowing. Set
`BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED=false` to restore the previous
behavior for new intake. The drop counter
`omi_batch_pipeline_intake_silence_drops_total` counts newly committed silent
units. The histogram `omi_batch_pipeline_intake_vad_speech_seconds` records
successful scans, including positive speech measurements. See the
[phone and intake contract](../../listen_pusher_pipeline.mdx#batch-upload-intake-silence).

## Reprocess one upload

1. In the authorized operator environment, resolve the exact owner's
   `bp_…` job ID to its intake row, content ID and ordered segment IDs. Read the
   job and artifact receipts for units with `intake_vad_speech_seconds=0` and
   `result.outcome=silence`. Use only the retained `audio_uri` from those
   rows. Check that each matching artifact has `intake_silence_audio=true`, a
   future `cleanup_after`, and no erasure intent. Stop on any missing,
   expired or revoked evidence.
2. Use `artifacts_for(store).fetch_audio(WorkItem.from_dict(job))` to read the
   generation-pinned WAV in memory. Load its authenticated context with
   `read_context`. Check the current privacy generation and source/target
   conversation before proceeding. Read the PCM frames from the WAV with
   `wave` and rebuild a canonical WAV using `audio_unit` so the new intake
   can write its own authenticated context. Keep the original capture times
   and order.
3. After approval for the specific replay and its STT spend, start a scoped
   operator process with `BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED=false`.
   Use `accept_upload` with the original owner and binding fields, the
   backfill lane and `paths=[]`. Supply `decode(max_seconds)` yielding the
   rebuilt `AudioUnit` objects in order. For a unit with
   `capture_time_trust=untrusted`, carry forward its stored capture time and
   recovery conversation ID in `stored_capture_at` and `recovery_id`. Preserve
   authenticated capture context needed for assignment, including the
   privacy-only source conversation, when present. Derive a new stable replay
   content ID from the original content ID and the ordered replay segment IDs
   with a dedicated replay prefix, and use a distinct stable job ID. Reusing
   the original content ID returns its original receipt. Reusing the replay
   identifiers on retry avoids repeating the replay.
4. Follow the replay job through ordinary admission and projection. Verify its
   status and any conversation it produced. The first upload keeps its
   original completion receipt. The original staging cleanup remains due at
   its original time.
