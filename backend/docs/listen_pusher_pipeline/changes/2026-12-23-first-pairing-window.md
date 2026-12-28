# First-pairing cloud window and phone-first upload telemetry

**What changed.** With `CLOUD_ADMISSION_GATE_ENABLED=true` and an active `cloud_admission_gate` rule, an enrolled
Free account has unlimited cloud transcription for seven days from first Omi pendant use
(R-20261223-01). Ring sync may stamp `users/{uid}.first_device_paired_at` late or never.
Admission also checks `omi` and `friend` conversation creation times. An expired stamp or use
at least seven days ago prevents renewal. The existing descending source/time index supports
at most two metadata queries of up to five rows each. Skip quarantined or malformed rows.
Reuse the history result for 15 seconds per account and stamp, checking expiry on each upload. Without reliable evidence the percentage upload gate
falls through to monthly admission. No app update or backfill is required.
The allowance answers `first_pairing_window` with no limit; Listen, sync and batch follow it through the one resolver.
`GET /v1/users/me/subscription` adds the optional `transcription_allowance.pairing_cloud_window_ends_at` (Unix seconds, stamp only).

`omi_sync_phone_first_uploads_total{plan,header}` counts sync uploads by `X-Omi-Phone-First`, gate on or off.

**What did not change.** The gate stays off by default. Off, no allowance, lock, read or payload changes.
A refused upload still returns before staging, custody and the Go engine pin.
Listen still stores audio for a user without credits; see the admission contract for the upload-only refusal.
