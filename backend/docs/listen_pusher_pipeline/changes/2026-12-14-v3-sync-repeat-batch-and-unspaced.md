# V3 dedupes batch-lane device-sync uploads and unspaced scripts (#28424)

Two gaps left repeated speech on cards when a pendant safety copy uploaded after a live session drop:

1. **Batch-lane safety copies (`final:batch:`)**: `sync_repeats.is_sync` and `sync_repeats.covers` only checked `sync:` scopes. Device-sync uploads processed through the batch transcription lane carry `final:batch:` scopes, which share the prefix with live Listen batch captures.
2. **Unspaced scripts (Japanese, Chinese, Thai, Hangul, Lao, Khmer, Myanmar)**: `WORD` grouped an entire space-free sentence into one token, so 3-word phrases, 6-word repeat runs, 3-word kept tails, and 8-word clock-offset anchors never matched, and `_trimmed` walked through punctuation without stopping at token boundaries.

## Change

Under the existing ops kill switch `CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE` (default `on`), in [Recording-derived conversations v3](../conversations-v3.md#recording-derived-conversations-v3):

- `sync_repeats.is_sync(segment, recording)` and `sync_repeats.covers(segment, recording)` inspect recording metadata (`record_lane_owner`, `sync_content_revision`, `sync_live_target`, `server_batch_only`, `server_batch_audio_start`) passed from `outline.stretches`, `sync_repeats.hide`, `sync_repeats.stored_segments`, and `planner.present_in`:
  - `final:batch:` segments on primary live batch captures (`batch_live_v1`, `batch_sync_v1`, server-batch rows, or unmarked live rows) remain non-sync and covering (`is_sync=False`, `covers=True`).
  - `final:batch:` segments on device-sync uploads (`sync_content_revision > 0` without live batch ownership, or explicit `sync_live_target=False` without live batch ownership) are treated as sync copies (`is_sync=True`, `covers=False`), so they cannot cover other sync copies and live batch captures cover them cleanly.
- `sync_repeats.WORD` and `sync_offset.anchors` use `regex` to split unspaced-script character clusters (including combining marks `\p{M}*`) while keeping spaced words/contractions whole, normalizing lookup keys with `NFC + casefold` and weighting spaced words (`2`) vs unspaced characters (`1`) so common short phrases stay below the match threshold while re-transcribed sentences and clock-offset anchors match without corrupting punctuation or combining marks when trimming.
