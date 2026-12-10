# Conversations v3 outline: titles and lines in the resolved output language

The outline prompt and its examples are English, and its closing rule ("write each title and line in the
language that stretch mainly uses") was not enough: on prod on 2026-12-09, 85 to 96 percent of v3 conversations of
Korean, Japanese, Russian and Chinese accounts carried an English title, and about half also an English one-line
overview, in 70 of 70 sampled accounts ([#27805](https://github.com/BasedHardware/omi/issues/27805)). The notes
written afterwards were in the right language, but v3 keeps the outline title once it is locked.

The outline now resolves one output language per stretch with the shared authority in
`utils/llm/output_language.py`: the owner's explicit language preference, else the stretch's capture language
(the row `language` of more than half of its lines) when the speech agrees with it. When that is a specific
non-English language, one sentence naming it is appended to the volatile outline instructions in both prompt
layouts. The cached provider prefix (`OUTLINE_CACHE_PREFIX`) is unchanged.

- English, mixed, sentinel (`multi`) and unknown stretches keep their messages and outline cache keys byte for
  byte. A pinned non-English stretch gets a new cache key once, so an open one is outlined again on its next pass.
  The stretch fingerprint and stretch key do not include the language.
- The kill switch is the shared `EPISODE_OUTPUT_LANGUAGE_PIN`: off restores the unpinned prompt here as on the
  other surfaces.
- Cost: one projected read of the language preference per account per process every ten minutes
  (`utils/conversations/v3/owner_language.py`, the same reuse window as the capture time zone), and local
  detection over at most the 40 longest lines of a stretch, only for an account with no preference and a
  non-English capture language.
- Existing conversations keep their stored titles. This change does not rewrite them.

Evidence (model `gpt-6-luna` through the real outline messages, real stretches read from prod, before and after on
the same lines): Japanese native titles 1 of 30 before and 43 of 43 after, lines 0 of 7 and 7 of 7; Russian 0 of 23
and 30 of 30, lines 0 of 6 and 8 of 8. A synthetic Korean stretch: 4 of 4 titles and the line in Korean after. An
English control is byte-identical. Tests: `tests/unit/test_conversations_v3_outline_language.py`.
