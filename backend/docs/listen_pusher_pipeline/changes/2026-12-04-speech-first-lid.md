# Legacy sync language ID hears speech, not silence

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

- *Speech-first LID on legacy sync* (per-account rule `speech_first_lid`, default off). Before a legacy sync file's
  probe (`batch_language.resolve_file`), strict local VAD (`offline_pcm_speech_segments`) measures its speech, up to
  600 s:
  - under 1 s: no probe and no vendor call; the file goes to Parakeet (declared language when Parakeet serves it,
    else `en`). Legacy sync has no empty-ASR recovery, so Parakeet's empty answer means no segments.
  - otherwise the probe is the packed speech (at most 30 s) instead of the raw first 30 s.
  - a VAD failure, audio that is not 16 kHz mono, or a file longer than 600 s without speech in its first 600 s
    keeps today's raw probe.
  Batch-pipeline intake is unchanged here. There, a sub-second unit sent to Parakeet would still start empty-ASR
  recovery and a Modulate call, because the batch-custody silence rule closes only zero measured speech. That part
  moves to a follow-up with that rule (SCA-6889, branch `fix/speech-first-batch-intake`).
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

**Unchanged.** Batch-pipeline intake, shadow intake, the GPU worker, recovery's `language_guarded` rules, the
quarantine drain (SCA-6641) and the vendor routing table.

**Metrics.** `omi_batch_pipeline_speech_probe_total{surface,outcome}` (speech, sub_second, silent, unscanned;
surface `prerecorded`) counts only admitted accounts. `omi_batch_pipeline_phantom_phrase_dropped_total{provider,outcome}` (utterance, partial).
Both are inside the sync profiles' `batch_pipeline_` keep rule.

**Rollout.** No rule exists, so a merge changes nothing for language ID. Internal allow list → 5% → 25% → 100%, 24 h
each. Clean: silent and sub-second outcomes rise with the admitted share while probe audio, Modulate seconds and the
`ja` share of `omi_batch_pipeline_language_detection_total` fall; vendor errors do not rise. Guard: real-word counts
on legacy-synced conversations of internal accounts do not fall. Rollback: deactivate the rule, or set either env
switch to false. No data migration.
