# 2026-11-30: the fast first transcript asks Soniox first

- **Why.** After a manual Finish the provider request was the longest step before the title and
  notes. Measured on production on 2026-11-30 with synthetic recordings: 20 s from record
  admission to the transcript for 3 minutes of audio, 35 s for 13 minutes (three chunks in
  parallel). The default prerecorded provider (Modulate) took 10 to 22 s for clips of 10 s to
  5 minutes; the Soniox file API took 2.5 s for 30 s, 6.4 s for 3 minutes and about 9 s for a
  five-minute chunk, three in parallel included.
- **Now.** `CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT` (default 0, a salted uid bucket) sends a
  chunked pass's chunks to the Soniox file API first, bounded by the pass's own 45 s deadline and
  polled every 0.5 s. Only where the default route is Modulate and Soniox accepts the row's
  language as a hint (or there is none).
- **Fallback.** A pass's first Soniox failure (rate limit, 5xx, timeout, malformed answer) moves the
  rest of that pass to the default provider, the failed chunk's one retry included. A local
  refusal posts nothing and the same request goes to the default provider.
- **Unchanged.** Privacy at every dispatch, the long budget reservations, one retry per chunk, the
  provisional write that batch replaces. Soniox already serves live streaming and prerecorded
  failover (`STTServingSurface.PRERECORDED`); each request deletes its file and transcription.
- **Watch.** `omi_conversations_v3_fast_finish_provider_requests_total{provider="soniox"}` by
  outcome, and `omi_conversations_v3_fast_finish_total`.
- **Production.** 100 on `backend-integration` (the record-admission carrier); unset elsewhere.
- **Rollback.** Set the percent to 0 through the deployer.
