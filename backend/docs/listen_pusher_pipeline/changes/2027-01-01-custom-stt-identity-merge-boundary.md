## Custom STT: live merge keeps an explicit speaker identity boundary

A custom STT provider can send adjacent `suggested_transcript` frames with the same
`SPEAKER_00` label and provider scope even when the speakers differ.
`TranscriptSegment.combine_segments`, used by `merge_live_segments`, could fold a guest's
words into the owner's turn or merge two different people under the first person's name.

The merge now requires matching `is_user` and `person_id` values. Segments with the same
identity can still join. Profile lookups, speaker recognition and manual assignment receipts
stay unchanged.
