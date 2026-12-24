# First-day recordings are exempt from the MCP/Chat activity gate

`OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED` skips L1 memory extraction for owners with no
hosted-MCP or Chat use in 14 days. It admits everyone until its markers cover 14
days. After that, a new owner who has not opened Chat yet would get no memory from
their first recording, so onboarding would show an empty "what Omi saved" screen.

A conversation that started within 24 hours of the account's sign-up now extracts
without a marker. It is the same first day as the
[lower word floor](2026-12-14-first-day-memory-floor.md). Everything else about the
gate is unchanged: later recordings, recordings dated before sign-up, the noise and
short-speech rules, and the kill switch.

The sign-up time is one Firebase Auth read (`account_created_at`), made only when the
row would otherwise be skipped as `inactive_owner`. If it fails, the gate applies and
`omi_fallback_total{component="conversation_finalization",from_mode="first_day_floor"}`
counts it.

Regression coverage: `tests/unit/test_l1_admission.py`.
