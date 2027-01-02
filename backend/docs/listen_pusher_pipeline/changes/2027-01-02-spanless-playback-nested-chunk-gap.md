# Spanless playback no longer adds silence after a nested chunk

The gap-filling merge in `download_audio_chunks_and_merge` moved its cursor backwards after a short chunk
nested inside a longer one, then inserted silence for time already covered. The cursor now only advances.
Overlapping speech is still kept whole. No feature flag is involved; the fix takes effect when this backend code is deployed.
Regression coverage: [`test_nested_short_chunk_does_not_rewind_the_cursor`](../../../tests/unit/test_audio_chunk_merge_overlap.py).
