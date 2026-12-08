# One speech floor for the native-record language proof and quarantine recovery

Per-account rule `speech_first_lid` (default off). One strict-VAD floor, 1 s
(`config/batch_language_recovery.SPEECH_FLOOR_SECONDS`), read in two places (SCA-6889):

- **Native-record language proof** (`utils/batch_pipeline/record_language.classify_wav`): a 30 s window with less
  than 1 s of strict-VAD speech is no longer sent to vendor LID and the self gate. Every window with speech must still
  pass both. A unit whose speech is spread thin is proven on its fullest window. A unit with under 1 s in total is
  refused as before. Before this change, near-silence read as `ja`/`nb`/`sv` froze the whole unit `und`.
- **Quarantine recovery** (`utils/batch_pipeline/quarantine_recovery.speech_floor_close`): a refused or empty unit
  that some VAD heard, where the strict CPU VAD, the bound worker GPU VAD receipt and the held census are all
  under the floor, settles `no_recoverable_speech` with no vendor call. It projects like silence.
  - The payload names the floor: `words_provider='strict_vad_speech_floor'`,
    `recognition_evidence={'strict_vad_speech': 'below_floor', 'floor_seconds': 1.0}`, and
    `worker_vad_speech_seconds` when only the worker heard it (no strict spans).
  - The start intent records `no_vendor_call.reason='speech_floor'`.
  - `held_result_allowed` accepts a guarded close only when the cumulative census is below the floor.
  - Before this change, Velma `multi` transcribed these units and made up text on the silence, labelled `legacy_sync`.

A unit no VAD heard keeps the existing silence rules. Rollback: deactivate the rule. Units already closed stay
closed, since their payload carries the floor it was closed under, and units already proven keep their proof.
