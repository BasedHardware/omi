[Regional playback](../audio-custody-and-playback.md) now rejects an oversized receipt list
before fetching any regional media metadata. The limit, retry error and routing flag are unchanged.
See `tests/unit/test_raw_live_receipt_stream.py` for the exact-limit and overflow cases.
