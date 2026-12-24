# First-day recordings are exempt from the MCP/Chat activity gate

`OMI_MEMORY_L1_ACTIVE_ONLY_ENABLED` skips L1 memory extraction for owners with no
hosted-MCP or Chat use in 14 days. It admits everyone until its markers cover 14
days. After that, a new owner who has not opened Chat yet would get no memory from
their first recordings, and skipped conversations are not extracted later.

The gate now ignores a recording that started within 24 hours of the account's
sign-up. It is the same first day as the
[lower word floor](2026-12-14-first-day-memory-floor.md). The whole day counts, not
only the first recording, because the first one is often a short test. Everything
else is unchanged: later recordings, recordings dated before sign-up, imported text
(`external_integration`), the noise and short-speech rules, and the kill switch.

The sign-up time is one Firebase Auth read (`account_created_at`), made only when the
row would otherwise be skipped as `inactive_owner`, and cached per process because it
never changes. If the read fails, the recording extracts, as it does when the activity
read fails, and
`omi_fallback_total{component="conversation_finalization",from_mode="first_day_floor",to_mode="admit"}`
counts it.

Regression coverage: `tests/unit/test_l1_admission.py`.
