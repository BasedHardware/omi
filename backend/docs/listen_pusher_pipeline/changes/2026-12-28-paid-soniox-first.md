# Soniox first for paid and trial batch audio outside Parakeet coverage

To improve transcription in languages such as Japanese, paid and active-trial owners now get healthy
Soniox first with Modulate as failover. Python selects the route for uploads (including Go session
metadata), native recordings and partial pages. The [batch routing contract](../batch-pipeline.md#batch-vendor-preference)
keeps the base upload table and native defaults for free or unknown owners. Existing jobs keep their stamps.

Deploy `backend-sync`, `backend-sync-backfill` and `backend-integration`. Check `event=batch_vendor_start`
by source, tier and provider alongside vendor health. These are admission decisions, not completed calls.

Rollback by setting `BATCH_VENDOR_PAID_SONIOX_FIRST_ENABLED=false` on all three services and redeploying.
