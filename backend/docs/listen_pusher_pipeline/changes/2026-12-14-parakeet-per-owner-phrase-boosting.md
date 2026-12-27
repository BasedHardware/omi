# Batch Parakeet can boost each owner's own phrases (dark)

The batch worker can now decode Parakeet with NeMo per-stream GPU phrase boosting: each window in a model batch can
carry its owner's vocabulary (at most 100 phrases), and the decoder favours those phrases for that window only.
Windows without a vocabulary decode exactly as before. This change ships the worker side only and keeps it off. No
caller passes vocabularies yet; the `/authorize-compute` piggyback that delivers them is a separate change.

`BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED` (default off, ramp in `config/feature-flags.yaml`) builds the one
Parakeet decoder with `enable_per_stream_biasing`, reserves room for 128 trees before the first CUDA-graph
capture (about 145 MiB), and puts a thin proxy on the decoder that supplies `multi_biasing_ids`. Off, or if the
biasing decoder cannot be armed, the worker pins the plain decoder as before.

The design follows the dev-L4 qualification of 14 December 2026 (omi-knowledge-base `861c22d2`,
`projects/compute-cost/evidence/2026-12-14-parakeet-gpupb-dev-l4-qualification.md`):

- **alpha 0.8.** It had zero distractor false positives, it lowered AMI-gold WER from 22.59% to 22.21%, and natural
  target recall rose 7.4 points.
- **One decoder, ids injected.** `partial_hypothesis` biasing crashes TDT `timestamps=True` in NeMo 2.7.1, and a
  second graph computer on the same model fails replay.
- **At most 128 resident trees.** They are keyed by `(owner_id, vocab_hash)`, and evictions run between batches on
  the GPU thread. The 129th live tree would reallocate and recapture. NeMo's unbounded `_BIASING_MODEL_CACHE` is
  never used.
- **Trees built on the CPU.** `ParakeetWords.prepare_vocabulary` builds them off the GPU thread (about 17 ms for 100
  phrases), so the GPU section pays only `add_model` and `remove_model` (about 1 ms each).
- **Boosting never fails a transcription.** An empty, malformed, failing or oversized vocabulary leaves that owner
  unboosted (`record_fallback`, component `stt_prerecorded`). A decoder rebuild that dropped the proxy fails the
  worker closed, like the CUDA-graph policy check.

Metrics: `omi_batch_asr_phrase_boost_{lookups_total,evictions_total,resident_trees,build_seconds,
reallocations_total,active}`. `reallocations_total` counts post-reservation reallocations, each a graph recapture,
and must stay 0.

Code: `backend/diarizer/batch_pipeline_phrase_boost.py`, `backend/diarizer/batch_pipeline_models.py`.

## PR 2: vocabularies through `/authorize-compute` (2026-12-17)

- **Opt-in, no new flag.** Only a worker whose boost is armed (`BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED=true`
  and arming succeeded) sends `X-Omi-Phrase-Vocabulary: 1`. Without it the server reads no vocabulary and the
  receipt is byte-for-byte today's. A new worker against an older server gets no vocabularies and decodes unboosted.
- **Server** (`utils/batch_pipeline/admission_vocabulary.py`). Per owner with an allowed lease: `{hash, phrases}`
  from `known_spellings.user_vocabulary(uid, include_memory=False, shared_seed=True).terms()` (explicit and learned
  terms, then People names; at most 100). Shared across pods in Redis for 15 min and in-process for 60 s; a failed
  load is retried after 60 s. Loads run on their own 4-thread pool, start beside policy, and are awaited at most
  0.25 s after every decision is final (never past the deadline). Metric:
  `omi_batch_pipeline_admission_vocabulary_total{outcome=served|pending|skipped|shared|loaded|failed}`; each `loaded`
  is 3 document reads, plus up to 200 People reads when the shared People seed has expired.
- **Worker.** `compute_client` parses entries leniently (leased owners only; a malformed entry is dropped, never a
  bad receipt) and hands them to `OwnerVocabularies.offer`, which keeps each owner's latest vocabulary (at most
  1024 owners) and builds trees on one `phrase-boost-prepare` thread. The single ASR call site passes
  `biasing=[vocabulary_of(owner) for row in batch]`, `None` for owners without one.
- **Rollback.** An opted-in response always carries `vocabularies` (possibly empty). A receipt without the field
  (an older or rolled-back server) makes the worker forget its allowed owners' vocabularies, so they decode
  unboosted rather than on stale phrases. An owner merely missing from the map (load pending) keeps its last one.
- **Empty-ASR recovery stays unboosted.** `recover_empty`'s single-item retry calls `transcribe_batch` without
  `biasing`, exactly as before this PR, so the recovery path keeps today's behavior.
- **Freshness.** A vocabulary edit reaches the worker within about 16 minutes (Redis TTL plus local TTL); the new
  hash is a new LRU key.

Code: `backend/utils/batch_pipeline/admission_vocabulary.py`, `backend/utils/batch_pipeline/admission.py`,
`backend/routers/batch_pipeline.py`, `backend/utils/batch_pipeline/compute_client.py`,
`backend/diarizer/batch_pipeline.py`, `backend/diarizer/batch_pipeline_phrase_boost.py`.
