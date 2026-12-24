# First-pairing cloud window and phone-first upload telemetry

**What changed.** With `CLOUD_ADMISSION_GATE_ENABLED=true` and an active `cloud_admission_gate` rule, an enrolled
Free account has unlimited cloud transcription for seven days from `users/{uid}.first_device_paired_at`
(R-20261223-01). The value is written once by the pairing transaction, so pairing again never renews the window.
The allowance answers `first_pairing_window` with no limit; Listen, sync and batch follow it through the one resolver.
`GET /v1/users/me/subscription` adds the optional `transcription_allowance.pairing_cloud_window_ends_at` (Unix seconds).

`omi_sync_phone_first_uploads_total{plan,header}` counts sync uploads by `X-Omi-Phone-First`, gate on or off.

**What did not change.** The gate stays off by default. Off, no allowance, lock, read or payload changes.
A refused upload still returns before staging, custody and the Go engine pin.
Listen still stores audio for a user without credits; see the admission contract for the upload-only refusal.
