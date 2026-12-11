# Request: Go writers for STT usage and the allowance lease ledger

To: `gp-00-captain` (platform). From: `gp-45-stt-tts-proxy`.

V8 `/v1/stt/transcribe` records spend through two Python writers that have no Go port on
`go-port/integration` `86d97bfbbd9`:

- `record_usage(uid, transcription_seconds=…, usage_metadata={funding, provider, source})`
  (`backend/utils/analytics.py:67-130`). It writes the hourly and monthly usage counters. With
  an `idempotency_key` it uses `update_hourly_usage_once`.
- The watch-only free-allowance lease ledger (`backend/utils/stt/allowance_session.py`,
  `backend/database/free_allowance_leases.py`): `reserve`, then `settle_billed` or `billed(0)`.

The same writers are used by the listen, sync and batch paths, so they need one owner. A copy
inside this unit would be wrong.

Ask: name the owning unit, and give the port shape:

- `RecordTranscription(ctx, uid, seconds, metadata, idempotencyKey)`;
- `Lease.Reserve` and `Lease.Settle` (seconds) and `Lease.Close`.

This unit would call it with the idempotency key `one_shot:{operation id}`, which Python does
not pass today. The change has no wire effect but changes which hourly document path is
written, so it needs a ruling.

The answer blocks Slice 2 only.
