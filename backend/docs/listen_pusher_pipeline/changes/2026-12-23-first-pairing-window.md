# First-pairing cloud window and phone-first upload telemetry

**What changed.** With `CLOUD_ADMISSION_GATE_ENABLED=true` and an active `cloud_admission_gate` rule, an enrolled
Free account has unlimited cloud transcription for seven days from first Omi pendant use
(R-20261223-01). Ring sync may stamp `users/{uid}.first_device_paired_at` late or never.
The 1% percentage upload gate checks only the user stamp for pairing. An expired stamp allows
refusal unless grace or support credit applies. Missing or live stamps fall through to monthly
admission. This can preserve monthly minutes for older owners without stamps. Release must
resolve that exception before expanding past 1%.

At monthly exhaustion and under named or full enforcement, check `omi` and `friend` creation
times to prevent a late stamp from renewing the window. The descending source/time index
supports at most two queries of five rows each, skipping quarantined and malformed rows.
No app update, history cache or backfill is required.
The allowance answers `first_pairing_window` with no limit; Listen, sync and batch follow it through the one resolver.
`GET /v1/users/me/subscription` adds the optional `transcription_allowance.pairing_cloud_window_ends_at` (Unix seconds, stamp only).

`omi_sync_phone_first_uploads_total{plan,header}` counts sync uploads by `X-Omi-Phone-First`, gate on or off.

**What did not change.** The gate stays off by default. Off, no allowance, lock, read or payload changes.
A refused upload still returns before staging, custody and the Go engine pin.
Listen still stores audio for a user without credits; see the admission contract for the upload-only refusal.
