# Spanless playback no longer adds silence after a nested chunk

The gap-filling merge in `download_audio_chunks_and_merge` moved its cursor backwards after a short chunk
nested inside a longer one, then inserted silence for time already covered. The cursor now only advances.
Overlapping speech is still kept whole.
