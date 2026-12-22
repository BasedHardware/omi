# "Process now" releases held audio (SCA-6157)

`POST /v1/users/cloud-held-audio/process` (header `Idempotency-Key`, body `{"conversation_id": ...}`) did not exist,
so the shipped app answered "Nothing is waiting to process" to every press. The [runbook](../../runbooks/batch-allowance-parking.md#process-now)
has the rules. In short:

- A press releases only that owner's `allowance_held` units of one conversation, newest first, 50 at most.
- A free owner (no funded allowance, not on a paid plan) gets 300 minutes of released audio per UTC month, counted on
  the owner's `allowance_holds` row. Each released unit carries `process_now`, which `admission.batch_admission`
  funds, so it is not parked again. Everyone else keeps the ordinary allowance: the press releases within the
  allowance left and admission still decides every unit.
- 200 counts, 402 no minutes, 404 nothing held, 409 another press running, 503 retry with the same key.
- Switch `BATCH_ALLOWANCE_PROCESS_NOW_ENABLED` (on unless off): off answers 503 and stops funding released units.
- The press runs no model: the speech-to-text unit completes, and conversation processing keeps its own funding check.
