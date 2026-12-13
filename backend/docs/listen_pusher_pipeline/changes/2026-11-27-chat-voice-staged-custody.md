# Chat voice staged-input custody

SCA-4775 moves chat voice scratch cleanup from URL creation to actual consumer termination. Delayed VAD/download/provider work therefore cannot delete the only staged generation before use. Expected silence and terminal provider failure also schedule cleanup, and SSE cancellation leaves the executor worker in control until it exits. SSE multi-language calls retain their existing `detect_language=False` behavior; REST language detection is unchanged.

Cleanup uses the uploaded GCS generation rather than a path alone. Every cohort stages chat scratch only in `BUCKET_TEMPORAL_SYNC_LOCAL`; regional-cache routing does not move multipart or decoded inputs to `BUCKET_AUDIO_DERIVED`. Account deletion still takes precedence and checks both supported layouts (`/tmp/{uid}_…` and `syncing/{uid}/…`) in the configured temporary and derived buckets. Exact-owner predicates apply to both erasure listing and verification without losing hold or generation checks. Consent and transcript-retention behavior is unchanged.

New uploads carry a per-object `customTime` one day after staging. The `daysSinceCustomTime: 0` rule matches objects whose stamped date has arrived. Before promotion, Release must apply and verify the rule on the resolved `BUCKET_TEMPORAL_SYNC_LOCAL` target and complete the soft-delete, versioning and privacy-erasure checks. [Release and rollback steps](../../runbooks/audio-cleanup-custody.md#install-and-verify-the-chat-voice-backstop)

After release, compare only bounded aggregate `omi_voice_transcription_completed_total{route="voice_chat_sse"}` and `omi_voice_transcription_completed_total{route="voice_rest_multipart"}` outcomes and latency on the new serving revision; do not export account, object, transcript or URL data.
