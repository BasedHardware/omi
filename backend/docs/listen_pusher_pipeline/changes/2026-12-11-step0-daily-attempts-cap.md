# Raise Step 0 Go Batch daily attempt cap and log admission refusals

On 2026-12-11 UTC, the single protected Step 0 owner (`GO_BATCH_SESSION_UID_ALLOWLIST`)
exhausted the hardcoded 500/day `batch-session-step0` Redis budget at `01:09:26Z`
(69 minutes after UTC midnight) while Step 0 admission was still at 0% (Python-pinned).
Because retries and pre-pin attempts consume slots and `GoAdmissionUnavailable` returned
`sync_unavailable_response()` (`503`, `Retry-After: 30`) silently without logging, every
subsequent `/v2/sync-local-files` request from that owner failed with an unattributed 503
for the remaining ~22.8 hours of the UTC day (~100 retries/hour), preventing backlog drain.

Changes:
- Raise `STEP0_DAILY_ATTEMPTS` from `500` to `20000` per UTC day in
  `backend/utils/batch_pipeline/go_session_intake.py` and update the corresponding
  `batch_pipeline_*_owners` planning budget in `.github/firestore-collection-budgets.json`
  (20,000 incremental pin reads/day max, ~$0.012/day; non-cohort owners still incur zero
  extra reads).
- Emit bounded structured warnings (`event=go_session_step0_admission`, static reasons
  only, no UID/PII) and increment `omi_batch_pipeline_go_step0_refusals_total{reason}`
  for Step 0 pre-pin refusals (`daily_attempt_limit`, `counter_unavailable`).
- Emit a log-only warning (`event=go_session_admission outcome=unavailable
  reason=owner_draining`) when a draining owner (`to_python`) fails closed in
  `admission_pin`.

[Protected Go Batch Step 0 intake](2026-12-08-protected-batch-step0-intake.md) · [Batch worker admission refusals](../batch-pipeline.md#batch-worker-admission-refusals)
