# Read the stored speech sample in memory

When an account has a stored speech sample but no usable voice embedding, live listening and owner recognition
rebuild the embedding from the sample. Both now read the sample as bytes through
`utils.other.storage.get_profile_audio_bytes` and pass it straight to the extractor. No scratch file is written, so
`load_owner_embedding` no longer takes a `read_file` argument.

Which account is matched, when the embedding is rebuilt and what is stored are unchanged. There is no flag, payload or
contract change. See [Speaker owner and teaching](../speakers.md) and
`tests/unit/test_speech_profile_sample_reading.py`.
