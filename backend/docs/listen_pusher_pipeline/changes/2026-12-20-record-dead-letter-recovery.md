# Recover retained admission refusals

The [record settlement contract](../../../utils/batch_pipeline/CONTRACT.md#record-barrier-settlement-2026-11-07)
now includes `record_admission_refused` in private OIDC requeue, retained stock
and committed inflow alongside `record_barrier_aged`. Repair the underlying
refusal first. Requeue preserves custody and enqueue time, so an unresolved
refusal can recur immediately. Deployment does not requeue existing jobs.

`BATCH_HELD_DEAD_LETTER_ENABLED` still defaults on. Disabling it stops new
dead letters and stock sampling while private recovery remains available.
The [Firestore emulator test](../../../scripts/record_dead_letter_emulator_test.py)
checks mixed stock, requeue, and privacy blocks.
