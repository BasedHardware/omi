# Protected Go Batch Step 0 intake

The protected production workerd install enables private HTTPS intake for the Go
session log. Release verifies the endpoint and authenticated callers before
moving the single approved owner's Batch pin from Python. The Cloud Run sync
edge reads the cohort from the versioned `GO_BATCH_SESSION_UID_ALLOWLIST` secret.
Keep its sole UID listed through any pause and until custody returns to Python.

The sync edge reserves one of 500 shared Redis slots per UTC day before each
cohort pin lookup. Retries and attempts whose pin lookup fails consume slots.
When the budget is exhausted or Redis is unavailable, the upload receives the
existing retryable HTTP 503 with `Retry-After: 30` before the Firestore pin
read, and the client retains local audio. Owners outside the cohort incur zero
extra pin reads.

Release drains and reconciles Go-owned work before completing the handback to
Python and rolling back the private listener. The protected install settings and
seven-day staging lifecycle prefix are in the rollout handoff.

[Batch session runtime contract](../../../../backend-go/internal/session/CONTRACT.md#runtime-binding) · [Batch worker admission refusals](../../listen_pusher_pipeline.mdx#batch-worker-admission-refusals) · [PR #27754](https://github.com/BasedHardware/omi/pull/27754)
