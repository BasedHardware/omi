# Let every reader use `session_audio_age_cover`

- **Date:** 2027-01-02
- **Area:** Go Batch playback audio saver (`backend-go/internal/adapters/sessionstore/playback_sample.go`, `owe_audio.go`). Contract: [playback saver claims](../audio-custody-and-playback.md#playback-saver-claims)

## Summary

`session_audio_age_cover` (migration 030) replaces `session_audio_age`. Two readers still needed the old index: the playback sample and the `owe-audio` inventory did not state the covering index's full predicate, so PostgreSQL could not use it, and `owe-audio` refused any other plan. Both now state it. `owe-audio` accepts either index.

Copies scheduled for a purge and refused phone retries are no longer read by either one. They were never eligible. `owe-audio` stops listing them under `erasing` and `unavailable`, and `omi_go_batch_session_audio_copy_not_kept` stops counting those of them that settled before December 23, 2026 at 04:29 UTC.

## Rollout note

This change keeps both indexes. A later migration drops `session_audio_age`, and only after this build serves on every workerd replica: an older build would scan the table for each playback sample without it.

## Verification

`TestPlaybackSamplePlan` and `TestOweAudioPlanAndSplit` require the covering index after the old one is dropped.
