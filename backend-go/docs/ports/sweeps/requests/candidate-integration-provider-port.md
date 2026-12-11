# Request: a Go port for task-provider dispatch

To: the action-items unit (`docs/ports/action-items/`, see its `requests/effects-job-family.md` and
`requests/tenant-callback-capability.md`). From: `gp-46-sweeps`. Blocks: sweeps Slice 3 (retiring
`POST /v2/candidate-integrations/sweep`).

## What

The candidate-integration outbox (`users/{uid}/candidate_integration_outbox/{candidate_id}`) records accepted tasks owed
to a user's task provider. Python delivers them inline on accept and repairs them with a 15-minute sweep
(`backend/utils/task_intelligence/candidate_integration_sweeper.py`). Go can replace the sweep with one queue job per row
(kind `candidate_integration_dispatch`) once a provider call exists in Go.

## Ask

A port, owned by action items, with this shape:

```go
type TaskProvider interface {
    // Create sends one task. op is the stable operation identity from queue.Guarded.Operation;
    // the provider adapter uses it as the idempotency key where the provider supports one.
    Create(ctx context.Context, g queue.Guarded, uid, taskID string, op string) (ProviderOutcome, error)
}
type ProviderOutcome struct {
    ExternalID string // empty unless accepted
    Class      string // accepted | not_sent | definite_error | in_doubt  (Python PROVIDER_ATTEMPT_* values)
}
```

It should be implemented for the same providers Python's `candidate_service.dispatch_task_integration_blocking` serves,
with the same outcome classification (`backend/database/candidate_integration_outbox.py`, `PROVIDER_ATTEMPT_RETRY_SAFE`).

## Why

Without it the Go kind cannot do the one thing the sweep does that matters: retry a known pre-accept failure. The
sweep's other dispositions (stale, generation-mismatch, malformed, in-doubt dead-letters, and recovery from a recorded
external id) are Firestore writes that Go can already make with `docstore.Fenced`.

## Test

Emulator vectors per disposition (sweeps DESIGN §8, Slice 3). Two concurrent jobs for one row create at most one
provider task.
