# 2026-12-13 — Batch realtime webhooks drain at app shutdown (SCA-3363 follow-up)

Batch-projected realtime deliveries (`utils/batch_pipeline/realtime_webhooks.py`, from
[2026-12-09](2026-12-09-batch-realtime-webhooks-and-admission.md)) run on a daemon event loop that
nothing stopped during app shutdown. After uvicorn printed "Application shutdown complete", interpreter
exit shut the shared executors while that loop still ran, so a part in flight failed its
`run_blocking(db_executor, ...)` app lookup or dedupe claim with `RuntimeError` and reached neither sink.
Prod (Dec 12-13, `backend-integration`): about 8 parts fleet-wide in 1.5 days, only on instance stops.

- `main.py` shutdown awaits `drain_batch_realtime_webhooks()` right after `stop_serving` (the last
  projection producer) and before `close_all_clients`.
- The drain refuses new parts and gives in-flight ones `DRAIN_TIMEOUT_SECONDS` (3 s, inside Cloud Run's
  10 s SIGTERM grace), then cancels the rest, logs `batch realtime webhook drain timed out cancelled=N`, and
  stops the loop. Projection never waits on it.
- A part offered after the drain began is counted as the new outcome `dropped_shutdown` on
  `omi_batch_realtime_webhook_dispatch_total`; it no longer restarts the loop.
- Contract: [Mobile local-preview lane](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on).
