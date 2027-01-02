### Keep audio-bytes consumers on the listen socket

[Local-preview admission](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on)
now checks `get_audio_bytes_webhook_seconds` and `is_audio_bytes_app_enabled`
at session bootstrap before pinning the grant. For an otherwise
local-preview-eligible session, when either is enabled (including webhook
interval `0`) or the lookup fails, admission returns `realtime_audio_consumer`
so the phone keeps streaming audio over `/v4/listen` and pusher continues
receiving opcode 101. Ineligible sessions skip the inventory and keep their
existing refusal reason. `_start_pusher` now checks
`private_cloud_sync_enabled` first so it does not repeat those reads.
`server_batch_only` still suppresses cloud live STT when active.
