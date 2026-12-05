# Language ID hears speech, not silence

Contract: [batch admission language](../../listen_pusher_pipeline.mdx). Related: the multilingual-profile rule
([2026-11-26](2026-11-26-multilingual-profile-routing.md)) and
[declared unsupported language route](2026-12-01-declared-unsupported-language-route.md).

**Problem.** Owners whose uploads go through batch language ID see invented text on Home: Japanese kana,
"Norsk teksting av …", "Terima kasih telah menonton", "Thanks for watching". On one internal account over
Dec 2–4, 89 of 218 Home cards carried such text and 28 had nothing else. 317 of the 318 invented segments came
from Modulate (Velma) `multi` transcripts. Three loops feed it:

1. *Language ID on raw audio.* A unit's raw first 30 s goes to vendor LID. On that account every non-English verdict
   came from a probe with under 1 s of strict-VAD speech (under 1 s: `ja` 53%; 1 s or more: `en` 74 of 74).
   Fleet, 3 days: 243k of 436k multilingual LID routes were `ja`. The unit then goes to Velma `multi` (legacy
   sync) or is refused by the GPU worker into recovery, and Velma invents text on near-silence.
2. *A silent unit's verdict spreads.* A multilingual verdict is remembered for the conversation
   (`language_decision_reuse`), so later units skip the probe and go multilingual too.
3. *The live profile learns noise.* `language_policy.observe` counted a provider-labelled live segment of any
   length ("うん。" as `ja`) toward `live_stt_language_sessions`, which trips the multilingual-profile rule and
   routes the owner's uploads through 1 and 2.

**Change.** Three parts, each with its own switch.

- *Speech-first LID* (per-account rule `speech_first_lid`, default off). Before a probe, strict local VAD
  (`offline_pcm_speech_segments`, the sampled path's VAD) measures the unit's speech, up to 600 s:
  - Batch intake (`intake._classify_unit` → `batch_language.speech_first_input`):
    - No speech at all: no probe and no vendor call. The unit is decided silent: the declared language when
      Parakeet serves it, else `en`, evidence `no_speech`. It is never remembered for the conversation. The GPU
      worker's proof check accepts `no_speech`, and its own strict VAD closes the unit as silence.
    - Under 1 s of speech: today's raw probe. Parakeet's empty answer for such a unit would still start empty-ASR
      recovery, which calls a vendor. Closing those as silence needs the batch-custody silence rule, a follow-up on
      SCA-6889.
    - 1 s or more: the probe is the packed speech instead of the raw first 30 s.
  - Legacy sync (`batch_language.resolve_file`): a file with under 1 s of speech goes to Parakeet with no probe.
    Legacy sync has no empty-ASR recovery.
  - A VAD failure, audio that is not 16 kHz mono, or a unit longer than 600 s without speech in its first 600 s
    keeps today's raw probe.
  - The check runs before the conversation memo, so a memo written from an earlier silent probe cannot send a
    silent unit to a vendor. A silent unit sends no audio anywhere, so it needs no probe authorization. The
    sampled path already ran VAD; its silent units are decided silent without a second scan. A declared language
    that is never probed pays no scan.
- *Profile learns from evidence* (`STT_LANGUAGE_LEARNING_EVIDENCE_REQUIRED`, default on). A provider-labelled
  live segment teaches `language_counts` only with at least 24 letters (a Han, kana, Hangul or Thai letter
  counts 3). Telemetry counts are unchanged. Profiles already poisoned age out over the 20-session window.
- *Subtitle credits are not speech* (`STT_PHANTOM_PHRASE_FILTER_ENABLED`, default on). A closed list of credit
  phrases is removed from Modulate batch utterances, only where the credit is a whole sentence ("… teksting av …", "Субтитры сделал …", "Продолжение
  следует", "Thanks for watching", "ご視聴ありがとうございました", amara.org and others). A trailing name is at most
  four tokens and stops at sentence punctuation. Real speech in any script is kept. An utterance of nothing but
  credits is dropped and is no language vote; a file of nothing but credits is an empty answer (as Velma's own
  silence answer is), not a parse error. On the provider route an empty answer is `empty_asr`, so it enters the
  same bounded recovery as Velma's silence today.

**Unchanged.** Shadow intake still probes raw audio (its comparison rows describe today's serving). Recovery's
`language_guarded` rules, the quarantine drain (SCA-6641) and the vendor routing table are untouched. The
language receipt maps `no_speech` to `unavailable` like any other non-`audio_lid`/`declared` evidence.

**Metrics.** `omi_batch_pipeline_speech_probe_total{surface,outcome}` (speech, sub_second, silent, unscanned) counts only
admitted accounts. `omi_batch_pipeline_phantom_phrase_dropped_total{provider,outcome}` (utterance, partial).
Both are inside the sync profiles' `batch_pipeline_` keep rule.

**Rollout.** No rule exists, so a merge changes nothing for batch LID. The GPU workers must run this build
before the first rule (an older worker treats a `no_speech` unit as having no proven language). Then: internal
allow list → 5% → 25% → 100%, 24 h each. Clean: silent outcomes rise with the admitted share while probe audio,
Modulate seconds and the `ja` share of `omi_batch_pipeline_language_detection_total` fall; Soniox seconds,
vendor errors and quarantine inflow do not rise. Guard: Parakeet empty-ASR share and words per speech second
must not fall more than 10% over a full 24 h window. Rollback: deactivate the rule, or set either env switch to
false. No data migration.
