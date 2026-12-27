[Playback saver claims](../audio-custody-and-playback.md#playback-saver-claims) now prioritize staged expiry
and prepay modeled work through workerd. Parallelism defaults to one. The chart remains disabled by default.
Verify with the session audio claim Postgres tests, Python saver worker and budget tests, and offline
`scripts/benchmark_audio_saver.py`.
