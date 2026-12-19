# Parked non-language empty_asr units go back to recovery

#28410. A dedicated default-off, bounded-rate pass returns parked, never-attempted non-language
`empty_asr` worker holds to ordinary recovery (`quarantined`/`held`), aligned with `#28519`
`age_deleted(job)` and strictly disjoint from `unsupported_language` (`#28412`). Contract:
[batch pipeline](../batch-pipeline.md#paid-quarantine-recovery-request-lifetime); operator steps:
[parked empty_asr recovery](../../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units).
Tests: [parked empty_asr recovery](../../../tests/unit/test_batch_parked_empty_asr_recovery.py).

## Parked language units (#28412)

The recovery sweep no longer parks a language-guarded hold that never had a recovery attempt; it
dispatches it. A default-off, scoped pass (`BATCH_PIPELINE_PARKED_LANGUAGE_RECOVERY_*`) returns
already parked units of that kind to ordinary language recovery, never a `session-staging/` input at
or past day 59 (#27930). Operator steps:
[language recovery](../../runbooks/batch-language-recovery.md#parked-never-attempted-units).
Tests: [parked language recovery](../../../tests/unit/test_batch_parked_language_recovery.py).
