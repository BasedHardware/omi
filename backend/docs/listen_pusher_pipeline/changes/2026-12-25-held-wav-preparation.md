# Held WAV preparation past one minute

SCA-10377 replaces the [60-second minimum](2026-12-22-held-audio-download-timeout.md)
after downloads still timed out before headers. A storage read alone can take 60 seconds.
The [download GET](../sync-and-recovery.md#held-audio-replay-acknowledgement) now gets
at least 90 seconds, leaving 30 seconds for transfer under the usual settings.
The server still checks privacy before sending headers. List and commit deadlines stay unchanged.

The backend deploy enables this change. Revert it to restore the previous deadline.
For successful preparations taking at least a minute, `held_audio_slow_preparation`
records worker time, metadata and payload read times, and WAV size. A worker can finish
after a request times out. Check HTTP status and response size in request logs for delivery.

See the [deadline tests](../../../tests/unit/test_timeout_middleware.py) and
[replay tests](../../../tests/unit/test_held_local_replay.py).
