# Sticky multilingual LID per conversation at sync intake

Contract: [batch admission language](../../listen_pusher_pipeline.mdx), the paragraph after
`multilingual_profile` on per-conversation LID decision reuse.

**Problem.** After multilingual-profile routing (#26431, `2026-11-26-multilingual-profile-routing.md`), sync
intake runs the paid Modulate LID probe (`resolve_language` → `detect`, up to 30 s of audio) on every unit of
every upload whose input is `multi`. In production that took probe audio from 246 to 1,167 audio-hours/day,
mostly the same conversations probed again on each upload; `ja` alone was 107k decisions/day, all routed
multilingual.

**Change.** `utils/batch_pipeline/language_decision_reuse.py` keeps one sticky decision per
`(owner, conversation)` in `batch_pipeline_{stage}_language_decisions`
(`database/batch_pipeline_language_decisions.py`):
- A fresh vendor answer (`audio_lid`) that **names a language Parakeet does not serve at or above the
  audio-LID confidence floor** (0.8, or 0.9 under 10 s) is recorded once. Noisy or low-confidence answers,
  supported languages such as an unsure English, self-gate (`self_lid`) verdicts, `und` and `unavailable`
  are never recorded (`audio_lid` is the only stored evidence),
  so one noisy unit cannot move a conversation off Parakeet. Each record holds language, confidence, evidence, probe seconds, `recorded_at`
  and `expires_at` seven days later. The write is one batch store transaction (`Store.run`) fenced like every
  other batch intake write: it first calls `FirestoreTransaction.check_privacy` with the probed unit's owner,
  source conversations and the privacy generation intake authorized, then re-reads the document in the same
  transaction. It writes only when the document is absent, expired, malformed or no longer reusable; a live
  decision another upload committed meanwhile is kept and adopted, never overwritten. If the fence refuses
  (account purge advanced or blocked the generation, the conversation has a deletion tombstone, a redirect or
  recording-privacy change), nothing is written, `fenced` is counted, and the upload keeps its own probe answer.
- Before probing a unit of an upload with a conversation id, intake reads that document once per upload.
  A live record is rebuilt into the same `LanguageDecision`, so `_frozen_language_proof` and everything
  downstream match a fresh multilingual answer. No probe guard and no vendor or self-gate call. Later units
  of the upload that recorded it reuse it too.
- A Parakeet-safe answer is never recorded or reused: such units keep probing one by one, so a later unit in
  another language still leaves Parakeet, and no unit inherits a Parakeet route. A stored decision that the
  current confidence floors would call safe is treated as a miss and probed again.
- Both probe sites use it: the per-unit loop in `accept_upload` (legacy draining or dark) and
  `_sample_language_units` (legacy ON). On the sampled path a live record refuses the upload to legacy at its
  first speech unit without a probe; only a speech unit's answer is recorded, never a silent unit's.
- Uploads without a conversation id, declared input languages (`resolve_language` would not probe) and the
  switch off do no reads or writes.

**Firestore cost.** One point read per conversation upload that reaches the probe step (no query, no retry,
5 s timeout). At most one fenced write transaction per upload, only after a fresh sticky answer and no reusable
record: the privacy fence's reads (5 on a live walk for one conversation, 7 with a capture-source conversation)
plus one re-read of the document, so in steady state about one per conversation per seven days. Budget:
`.github/firestore-collection-budgets.json`.
The doc id is `document_id_from_seed('user:{uid}:batch_language_decision:{conversation_id}')`. The body holds
no content; besides the decision it carries the erasure keys the other batch rows carry, `owner_key` (hashed)
and `conversation_id`.

**Erasure.** `language_decisions` is in the account purge's table list (`database/batch_pipeline_purge.py`,
matched on `owner_key`) and appended last to the resumable conversation purge's `DEPENDENT_TABLES`
(`database/batch_pipeline_conversation_purge.py`, matched on `conversation_id`; appending keeps every older
checkpoint's table index valid). Each owner scan is one more bounded `owner_key` query per namespace per purge. `deploy/batch-pipeline/language-decision-retention.json` declares the `expires_at` TTL for both stages;
readers ignore expired rows, so the TTL policy only reclaims storage.

**Failure.** Any read or write error logs one bounded line, `event=batch_language_decision_reuse
outcome=read_error|write_error exception_type=...` or `outcome=fenced` (no ids or content), and the unit
probes exactly as before.
After a read error the upload writes nothing. A write error never fails the upload.

**Metrics.** `omi_batch_pipeline_language_decision_reuse_total{outcome}`: `reused` per unit that skipped its
probe, `miss` and `read_error` per upload read, `recorded`, `adopted` (a concurrent upload's live decision was kept), `fenced` and `write_error` per write attempt. A reused
decision also increments `omi_batch_pipeline_language_detection_total` (and the `stt_selection` fallback
event) with the labels a fresh multilingual decision gets, so decision counts do not drop.

**Rollout.** Default on. The kill switch is `BATCH_LANGUAGE_DECISION_REUSE_ENABLED`; setting it `false` restores per-unit
probing with no reads or writes. **Before the first deploy that carries this change, the release lane applies the TTL
policy** (`scripts/batch_pipeline_ttl.py --policy deploy/batch-pipeline/language-decision-retention.json --apply`) and
confirms it reports ACTIVE, so no row outlives its seven days. Readback after backend-sync serves it: probe audio-hours/day
(`omi_batch_pipeline_language_probe_audio_seconds_total`) against the 1,167 h/day baseline, and the
`reused`/`miss` ratio. The TTL policy needs the operator `scripts/batch_pipeline_ttl.py --policy deploy/batch-pipeline/language-decision-retention.json --apply` step; until
then expired rows stay but are never reused.

**Not changed.** Legacy sync's own per-file `resolve_file` probes (prerecorded surface) after a sampled
refusal, the LID engine, its confidence floors and the worker language barrier.
