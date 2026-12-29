# Sync queue entrypoint

Workerd mounts only POST `/v2/sync-jobs/run` when both
`WORKER_SYNC_JOBS_AUDIENCE` and `WORKER_SYNC_JOBS_CALLER` are configured.
Removing both unregisters it. Sender configuration never opts in a receiver.
The worker checks the Google issuer, audience, verified email and exact caller
before reading the body. See cmd/workerd TestSyncJobsSelectionAndOIDC.

**Keep the queue pointed at its current handler.** The three production
consumer ports are deliberately unbound. Valid live deliveries get 409 locked,
including the last attempt. No task is transferred to Python or acknowledged
as processed. Before routing, bind native final-pass and reprocess outbox
consumers and a labels-only runner with durable ownership, deletion checks,
budgets and settlement. Verify the listener timeouts against their runtime.
A 409 consumes a queue attempt and cannot substitute for a working consumer.

* TestDispatchFastAPI compares live-kind validation, synthetic outcomes and
  retired deliveries with FastAPI. Standby takes precedence over validation.
* TestLabelSlots checks concurrency, last-attempt shedding for a **bound**
  runner and release after failure. TestDeliveryFailure covers cancellation,
  size limits, retry responses and empty outcomes.

Regenerate the fixtures from backend/ using the offline test environment
documented in ../syncintake/README.md and this package's testdata/record.py.
