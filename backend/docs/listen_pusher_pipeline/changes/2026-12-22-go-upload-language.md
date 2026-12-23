# Go Batch uploads follow Python's language rule and decode refusal

Two gaps in the hand-over of a phone upload to Go Batch (`utils/batch_pipeline/intake.py`).

- **Language.** Go sent the declared language to the GPU worker as proof. For a person whose recent live speech
  shows a language Parakeet cannot transcribe (`pin_untrusted`), a supported declaration is usually the app
  language, so their speech was transcribed as English. `go_session_language` now sends `multi`. The worker refuses
  speech in `multi`, and workerd hands the chunk to Modulate, then Soniox. Declared languages Parakeet cannot serve,
  single-language mode and undeclared languages are unchanged. No document read is added.
- **Undecodable audio.** A proven decode fault inside Go admission answered a retryable 503, so one corrupt file held
  the phone's older uploads. It now gets Python's 400 `audio_decode_failed`, remembered for the same five minutes.

Unlike Python, Go has no per-unit language check, so these users' English chunks go to the vendor too.

Rollback: `BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED=false` (also restores Python's former rule) and
`SYNC_DECODE_FAILURE_TERMINAL_REFUSAL=false`.
