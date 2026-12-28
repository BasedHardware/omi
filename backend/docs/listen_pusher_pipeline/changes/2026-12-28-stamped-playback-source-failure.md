# Permanent stamped playback source failures

[Audio custody and playback](../audio-custody-and-playback.md) now keeps the exact integer raw sample offset when a stamped playback cut crosses the encoded/raw boundary. A boundary fragment with one uncovered sample no longer gets an offset recomputed from rounded epoch timestamps and rejected at the end of the raw pack.

Stamped source reads retain a closed failure reason such as `missing_blob`, `decrypt_error`, `decode_error`, `raw_pack_unreadable`, or `fragment_incomplete`. Backend-sync logs `audio_merge_source_unreadable` with those reason names, rather than collapsing every empty source read into `stamped playback source could not be read`.

A permanent failure becomes `source_unreadable` immediately: it does not consume the remaining audio-merge attempts and recovery does not queue the same unreadable fingerprint again. Playback fails closed for the stamped conversation instead of publishing the readable part as a partial artifact with a shifted timeline. Transient source and storage failures retain the existing retry path.

There is no new flag or deployment routing change. Python backend-sync remains authoritative; this PR does not enable the separate Go audio-merge worker. Synthetic unit coverage exercises boundary cutting, single-reason classification, immediate terminal handling, and recovery suppression.
