# Retire the dark regional route for pusher PCM chunk batches

**What changed.** `AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT` and `audio_archive.regional_chunk_bucket` are
deleted. `upload_audio_chunks_batch` writes new pusher PCM chunk batches to the private sync bucket, which is
what every account got at percent 0. The registry row moves to `retired:` in `config/feature-flags.yaml`.

- Unchanged: chunk listing, reads, the v2 collision check and deletion still cover both the private bucket and
  `BUCKET_AUDIO_DERIVED`, so any chunk already in the derived bucket stays readable, protected from a
  divergent rewrite and deletable. The batch worker still admits retained-audio references to that bucket.
- `AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED` and `AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT` (step 1 of the bucket
  move) are untouched.
- The key leaves the prod pusher Helm values, the pusher-only allow-list in
  `scripts/verify_pusher_cohost_env_diff.py` and the deployment-setting classification.

**Contract.** The listen and pusher env contract lives in
[`listen_pusher_pipeline.mdx`](../../listen_pusher_pipeline.mdx).

**Why.** Created 2026-11-01 as step 2 of the bucket move, held at 0 behind the step-1 readout, set only on the
prod pusher, always to 0.

**Output.** Unchanged for every user: at percent 0 the function returned the private bucket for every owner.

**Rollback.** Revert the PR. It restores a route that stays dark until the percent is raised.

**Readback.** Pusher chunk upload failures and `omi_fallback_total` hold against the prior 24 h.
