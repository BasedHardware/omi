# First-day recordings can yield a memory below 30 owner words

A new owner's first recording is usually one or two sentences. The
[L1 word floor](2026-11-10-l1-noise-skip.md) dropped it (`short_owner_speech`),
so onboarding that shows "what Omi saved" had nothing to show.

When the only reason to skip is `short_owner_speech` and the conversation
started within 24 hours of the account's sign-up, the floor is
`L1_FIRST_DAY_MIN_OWNER_WORDS` (5) instead of `L1_MIN_OWNER_WORDS` (30). The
12-word notes floor, the noise and media verdicts and the privacy gate are
unchanged, and they are decided before the account is read. A conversation dated
before sign-up keeps the normal floor.

The sign-up time is one Firebase Auth read (`account_created_at`), made only for
rows that would otherwise be dropped. If it fails, the normal floor applies and
`omi_fallback_total{component="conversation_finalization",from_mode="first_day_floor"}`
counts it. `EPISODE_COMPOSER_REUSE` still switches the whole word floor.

Regression coverage: `tests/unit/test_l1_admission.py`.
