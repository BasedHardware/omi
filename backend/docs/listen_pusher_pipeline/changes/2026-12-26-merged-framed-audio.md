# Merged recordings own their framed audio

Copying a framed playback file used to leave its receipt pointing to the source recording.
Deleting that recording removed the manifest needed to list and play the merged audio.

The merge now verifies the original media and manifest, commits the same encoded audio and
frame table under the target recording, and publishes the playback file with the new receipt.
Each file is written once even when gaps split it into multiple playback spans. A failed
copy stops the merge before source deletion.

`AUDIO_CUSTODY_FRAMED_PERCENT` stays at zero. Even at zero, merging an existing receipt can
make `backend-sync` reserve a Firestore `raw_live_routes` row, write regional `raw-live/` media
and its `audio-outbox/` manifest, and publish the destination receipt. See the
[custody contract](../audio-custody-and-playback.md#durable-audio-outbox-default-on)
and [rollback permissions](../../runbooks/audio-durable-outbox.md).

The merge skips a second copy under `set-aside/` only for the exact bucket, path and generation
of each successfully recommitted source object. Other audio and sibling manifests stay protected.
The [merge regression tests](../../../tests/unit/test_merge_keeps_skipped_audio.py) check storage
counts and playback after two merges and source deletions with standard and enhanced protection.
