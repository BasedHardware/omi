# Merged recordings own their framed audio

Copying a framed playback file used to leave its receipt pointing to the source recording.
Deleting that recording removed the manifest needed to list and play the merged audio.

The merge now verifies the original media and manifest, commits the same encoded audio and
frame table under the target recording, and publishes the playback file with the new receipt.
Each file is written once even when gaps split it into multiple playback spans. A failed
copy stops the merge before source deletion.

The [custody contract](../../runbooks/audio-durable-outbox.md) and the default of zero for
`AUDIO_CUSTODY_FRAMED_PERCENT` are unchanged. The [merge regression tests](../../../tests/unit/test_merge_keeps_skipped_audio.py)
check playback after two merges and source deletions with standard and enhanced protection.
