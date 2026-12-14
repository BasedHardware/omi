# One per-user vocabulary for live STT and notes; name evidence on Who-is-this cards

**What changed.**

- `utils/llm/known_spellings.user_vocabulary` is the only vocabulary reader. It returns explicit terms
  (`transcription_preferences.vocabulary`, then accepted Dream spellings), trusted People names, and proper
  nouns found in at least two memories (or one memory the user wrote or confirmed), read from at most 60
  memories through `MemoryService` on every request. `utils/dream_vocabulary.keyterms` no longer reads Dream vocabulary itself;
  it adapts the shared provider for STT, bounded to 0.75 s per connect.
- `DREAM_AGENT_VOCABULARY_STT` now defaults on. The managed live chain passes the keyterms to Parakeet as before
  and to Soniox as `context.terms` (240-character budget, explicit terms first). The notes "Known spellings" block
  renders the same provider output.
- "Who is this?" identify cards offer People named in the conversation (calendar invitees, spoken whole names or
  a first name only one trusted person carries) after voice matches and before recent people
  (`SPEAKER_NAME_EVIDENCE_SUGGESTIONS`, default on). The card still needs the user's answer; nothing is labeled,
  enrolled or created from name evidence (SCA-5294).

**Contract.** [Live listen: keyterms](../live-listen.md). Soniox context format and limit:
https://docs.soniox.com/stt/concepts/context.

**Cost.** Soniox bills context as input text tokens ($4/M real-time, https://soniox.com/pricing). On
2026-12-14 (24 h, GMP) Soniox served 29,720 live connects and 14,000 idle reopens; at a full 240-character
budget (<= ~100 tokens) that is <= ~$18/day. Batch Soniox (~125k paid calls/day) does not receive context.
Firestore per live connect: one Dream vocabulary read, one People generation read, and up to 60 memory reads
(memories are never cached across requests, so revocation applies at once): ~1.8M reads/day at 29.7k connects,
about $1/day. Trusted People names are shared in Redis keyed by the People generation (6 h TTL).

**Not changed.** Batch Soniox and Modulate requests, the unmanaged receiver, watched-stream and live-words Soniox
callers, manual speaker precedence, and owner-absence proof.

**Rollback.** `DREAM_AGENT_VOCABULARY_STT=false` (no Soniox context, preference keyterms only),
`USER_VOCABULARY_MEMORY_SEED=false` (no memory read), `SPEAKER_NAME_EVIDENCE_SUGGESTIONS=false` (recency order),
or revert the PR.

**Readback.** No rise in Soniox config-frame rejections (`soniox_death_reason` invalid_request) or
`stt_live_session` vocabulary fallbacks; Soniox month spend slope within the estimate.
