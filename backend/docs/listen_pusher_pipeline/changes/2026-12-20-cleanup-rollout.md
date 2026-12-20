# Legacy sync and batch cleanup rollout checks

The [cleanup custody contract](../sync-and-recovery.md#legacy-sync-staging-and-batch-cleanup-custody)
depends on the storage policies for every staging bucket. Audit lifecycle and
retention settings first. Application holds cannot prevent GCS lifecycle deletion.

After T3b, the rollout lead deploys the cleanup image to API privacy-purge
services before deploying it to sync, backfill and batch cleanup workers.
Verify the serving release identity, inspect hold and progress logs, and check
the approved synthetic privacy canary separately.

The [custody runbook](../../runbooks/audio-cleanup-custody.md) covers release
checks and the remaining reconciliation work for retained legacy data.
