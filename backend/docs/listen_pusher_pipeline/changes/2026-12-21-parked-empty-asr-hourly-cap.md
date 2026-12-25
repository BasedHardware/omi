# Charge parked empty_asr recovery when the unit moves

[Parked empty_asr recovery](../../runbooks/batch-language-recovery.md#parked-non-language-empty_asr-units)
now checks and increments the shared UTC hour count in the same Firestore transaction that
returns a unit to `quarantined`/`held`. Each retry samples the clock again. A late page checkpoint
updates only the walk position and cannot replace the next hour's charges. A failed dispatch
leaves the charge in place and the unit available to ordinary recovery.

The [recovery contract](../batch-pipeline.md#paid-quarantine-recovery-request-lifetime), control
document, flags and limits are unchanged. Older workers can still checkpoint counts until drained.
See the [sweep regressions](../../../tests/unit/test_batch_parked_empty_asr_recovery.py) and
[Firestore race](../../../tests/integration/test_batch_parked_empty_asr_firestore.py).
