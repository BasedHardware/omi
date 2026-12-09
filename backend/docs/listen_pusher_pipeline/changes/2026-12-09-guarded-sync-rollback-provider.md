# Guarded sync units use Modulate during legacy ON rollback

For sync uploads already admitted to batch, the guarded-unit provider path sends
units with unsupported or unknown languages to built-in Modulate when the owner's
legacy sync mode is `ON`. This keeps the rollback on the built-in multilingual
route when a batch vendor table is configured. In `DRAINING` and `DARK`, guarded
units remain eligible for the configured vendor table and use built-in Modulate
when the table is unavailable.

This applies when `BATCH_ADMISSION_GUARDED_UNIT_PROVIDER_ENABLED` enables guarded
unit routing. See the [legacy sync retirement contract](../../listen_pusher_pipeline.mdx#cohort-scoped-legacy-sync-retirement)
and the mixed-unit vendor cases in `backend/tests/unit/test_batch_provider_stt.py`.
