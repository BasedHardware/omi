# Parked non-language empty_asr units go back to recovery

#28410. A dedicated default-off, bounded-rate pass returns parked, never-attempted non-language
`empty_asr` worker holds to ordinary recovery (`quarantined`/`held`), aligned with `#28519`
`age_deleted(job)` and strictly disjoint from `unsupported_language` (`#28412`). Contract:
[batch pipeline](../batch-pipeline.md#paid-quarantine-recovery-request-lifetime); operator steps:
[parked empty_asr recovery](../../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units).
Tests: [parked empty_asr recovery](../../../tests/unit/test_batch_parked_empty_asr_recovery.py).
