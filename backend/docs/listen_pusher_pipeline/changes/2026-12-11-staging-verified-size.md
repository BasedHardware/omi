# Verified upload sizes for staging reads

[Batch staging](../sync-and-recovery.md#legacy-sync-staging-and-batch-cleanup-custody) can skip a metadata request when the same process observed the exact sealed size and metageneration after a successful upload. The cache holds at most 4,096 entries for ten minutes. An entry binds the digest of the generation-pinned URI to the protection level and privacy generation. It contains no payload or access decision.

Every read validates the reference and current access, reserves the encrypted size against any read budget, downloads the exact generation, authenticates the envelope and rechecks access. A changed metageneration triggers a pinned reload under the same budget. Cache misses, including reads on other workers, take the original path. Recovery observations and voice evidence keep their own rules.

Set `BATCH_STAGING_VERIFIED_SIZE_REUSE_ENABLED=false` to restore metadata reads. Compare `omi_gcs_read_calls_avoided_total` with `omi_gcs_read_replacement_calls_total` for `change="staging_upload_size"`. See `test_batch_pipeline_artifacts.py`.
