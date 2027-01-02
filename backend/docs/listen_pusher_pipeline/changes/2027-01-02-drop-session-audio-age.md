# Drop the superseded `session_audio_age` index

- **Date:** 2027-01-02
- **Area:** Go Batch playback audio saver (`backend-go/internal/adapters/sessionstore/migrations/032_drop_session_audio_age.sql`)

## Summary

`session_audio_age_cover` (migration 030) replaces `session_audio_age`. Keeping both doubles the age-index writes.

1. **Migration 032** is manual-only and optional until installed. It fails unless the covering index is valid and ready, and it refuses to drop the old index on a populated table. Only an empty installation drops it inside the migration.
2. **Two readers still needed the old index.** The playback sample (`playback_sample.go`) and the `owe-audio` inventory (`owe_audio.go`) did not state the covering index's full predicate, so PostgreSQL could not use it, and `owe-audio` refused any other plan. Both now state it. `owe-audio` accepts either index until the old one is gone.

Copies scheduled for a purge and refused phone retries are no longer read by either one. They were never eligible. `owe-audio` stops listing them under `erasing` and `unavailable`, and `omi_go_batch_session_audio_copy_not_kept` stops counting those of them that settled before December 23, 2026 at 04:29 UTC.

## Rollout note (non-transactional `CONCURRENTLY`)

1. Deploy a workerd built from this change to every replica. An older build would scan the table for each playback sample once the old index is gone.
2. Confirm that `session_audio_age_cover` is `indisvalid AND indisready`.
3. Run `DROP INDEX CONCURRENTLY IF EXISTS session_audio_age;` outside a transaction.
4. Record `032_drop_session_audio_age.sql` with a manual `workerd migrate`.

To roll back step 3, build the index from migration 026 again with `CREATE INDEX CONCURRENTLY`.

## Verification

- `TestInstallSchema` covers the optional and manual-only behavior, a missing, invalid, unready or foreign covering index, the populated-table refusal, and the empty installation.
- `TestPlaybackSamplePlan` and `TestOweAudioPlanAndSplit` require the covering index after the old one is dropped.
