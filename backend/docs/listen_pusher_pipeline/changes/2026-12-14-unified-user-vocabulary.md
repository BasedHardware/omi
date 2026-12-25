# One per-user vocabulary for STT and notes; Modulate custom terms, no Soniox context; multilingual batch split

**What changed.**

- `utils/llm/known_spellings.user_vocabulary` is the shared reader for vocabulary. The notes "Known
  spellings" block uses accepted Dream vocabulary and trusted People names. STT also uses
  `transcription_preferences.vocabulary` and proper nouns found in at least two memories (or one memory the
  user wrote or confirmed), read from at most 60 memories through `MemoryService` per request.
  `utils/dream_vocabulary.keyterms` adapts the shared provider for STT, bounded to 0.75 s per read. An
  explicit spelling wins over the same People name. SCA-9247 removed the preference and memory queries
  from conversation processing.
- `DREAM_AGENT_VOCABULARY_STT` now defaults on. Parakeet takes the terms as keywords, as before. Modulate Velma-2
  takes them as `custom_terms`: managed live sessions send `{"custom_terms": [...]}` as the first text frame
  before audio, and the batch provider stage sends it as the `config` form field
  ([Velma custom terms](https://docs.modulate.ai/guides/stt-enrichment-features)).
- **Omi does not send custom vocabulary to Soniox**, live or batch (David 2026-12-14). Soniox bills context as
  input tokens on every request and config frame, idle reopens included (https://soniox.com/pricing). Its
  configs carry no `context`; `utils/stt/soniox.py` says so at the config frame.
- Batch routing (SCA-4917): the prod route table `cjk-soniox-1214` starts CJK and code-switched audio on Soniox:
  `und` (how `multi`/unknown units reach vendor selection), `zh`, `ja`, `ko`, `yue`, `vi`, `th`. Every other
  language Parakeet cannot serve (`ar`, `hi`, `he`, `tr`, `id`, ...) now starts on Modulate. Each keeps the other
  vendor as failover. Both vendors stay behind the provider stage's strict-VAD speech floor
  (`BATCH_VENDOR_MIN_SPEECH_SECONDS`, 2 s): units below it are answered as silence without a vendor call.
  English and Parakeet languages are unchanged.
- "Who is this?" identify cards offer People named in the conversation (calendar invitees, spoken whole names or
  a first name only one trusted person carries) after voice matches and before recent people
  (`SPEAKER_NAME_EVIDENCE_SUGGESTIONS`, default on). The card still needs the user's answer; nothing is labeled,
  enrolled or created from name evidence (SCA-5294).

**Contract.** [Live listen: keyterms](../live-listen.md), [batch vendor routing](../../batch-pipeline-serving.md).

**Cost** (24 h to 2026-12-14 20:50 UTC, GMP `omi_batch_pipeline_vendor_attempt_audio_seconds_by_bucket_total`
and `omi_batch_pipeline_vendor_attempts_total`). Batch Soniox handled 925 audio-h in 114,948 paid calls. Batch
Modulate handled 386 audio-h in 24,565.
- Modulate `custom_terms`: $0. The billing page (https://platform.modulate.ai/pricing) lists no fee. The marketing
  comparison (https://www.modulate.ai/pricing) shows "Keyterm prompting $0.02/hr". If that applied, the worst
  case is <= ~482 audio-h/day x $0.02 = <= ~$10/day. Readback checks the Modulate usage dashboard.
- Routing split: at most ~96 audio-h/day moves from Soniox to Modulate. That is Soniox `ar` 16.3 + `he` 9.9 +
  `hi` 9.2 + `modulate_tail` 60.8, and the last bucket still holds `vi`/`th`/`yue`, which stay on Soniox. At
  ~$0.10/h Soniox async against $0.03/h Velma batch plus $0.02/h diarization, the split saves <= ~$5/day.
- Soniox context: $0; the earlier design's <= ~$18/day for live context is deleted before it served.
- Firestore: each Modulate batch call reads its vocabulary (<= ~63 reads, memories never cached). At ~37k
  calls/day after the split that is <= ~2.3M reads/day, about $1.4/day. Each live connect reads the same, as
  before.

**Kill switches.** `DREAM_AGENT_VOCABULARY_STT=false` sends Modulate no `custom_terms` and gives Parakeet the
preference terms only. `USER_VOCABULARY_MEMORY_SEED=false` drops the memory read.
`BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED=false` serves `BATCH_VENDOR_ROUTE_TABLE_PREVIOUS` (`soniox-unsupported-1127`,
every language Parakeet cannot serve on Soniox). `SPEAKER_NAME_EVIDENCE_SUGGESTIONS=false` restores recency order.
Or revert the PR.

**Readback.** No rise in Modulate batch `invalid_response`/`error` attempts or live connect failures after
`custom_terms`. The vocabulary fallback (`batch_provider_stt`, `stt_live_session`) stays rare. Vendor audio by bucket
(`..._attempt_audio_seconds_by_bucket_total`) shows `ar`/`hi`/`he` on Modulate and `zh`/`ja`/`ko` on Soniox. The Modulate usage dashboard shows no custom-terms charge.
