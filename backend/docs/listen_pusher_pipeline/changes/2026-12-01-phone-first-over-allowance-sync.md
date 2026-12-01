# Phone-first over-allowance sync uploads stay on the phone (SCA-6157 C)

**What changed.** A sync upload (`POST /v2/sync-local-files`) carrying `X-Omi-Phone-First: 1` from a free owner
whose upload the intake allowance probe refuses is answered `202 {"status": "kept_on_device",
"reason_code": "keep_on_device", "retry_after": ..., "poll_after_ms": 0}` instead of being parked
(`allowance_held`). The status poll returns the same status from a receipt-only `intakes` row. The request's
staged batch audio is released to the retention sweeper at once. Record custody treats the answer as a refusal,
so the phone keeps the WAL and transcribes it on the device (`POST /v1/conversations/from-segments`, no
allowance cost).

**Why.** David, 2026-12-01: the free tier is phone-first. Server-held free stock caused the December 1 release
burst and expires unprocessed.

**Unchanged.** Clients without the header, paid and trial owners, provider-routed uploads and server-held audio
(record custody, cap-hold adapter, repair, coalescing, automatic release) park as before.

**Flags.** `BATCH_ALLOWANCE_KEEP_ON_DEVICE_ENABLED` (on unless `off`), effective where
`BATCH_ALLOWANCE_INTAKE_PARK_ENABLED` is on (backend-sync). Runbook:
`docs/runbooks/batch-allowance-parking.md`, section "Phone-first free tier and owner-chosen processing".
