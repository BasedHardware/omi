### Keep audio-bytes consumers on the listen socket

[Local-preview admission](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on)
now checks `get_audio_bytes_webhook_seconds` and `is_audio_bytes_app_enabled`
at session bootstrap before pinning the grant. When either is enabled (or the
lookup fails), admission returns `realtime_audio_consumer` so the phone keeps
streaming audio over `/v4/listen` and pusher continues receiving opcode 101.
`server_batch_only` still suppresses cloud live STT when active.
