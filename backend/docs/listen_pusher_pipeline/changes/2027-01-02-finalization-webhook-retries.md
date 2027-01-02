# Webhook retries during conversation finalization

The [Cloud Tasks worker](../conversation-lifecycle.md#21-durable-finalization-ownership)
returns HTTP 409 after recording a retryable app delivery failure. This keeps
the task eligible for redelivery without counting an app outage as a worker 500.
The attempt budget, final drop, webhook health policy and flags are unchanged.

The synthetic 503 case in `backend/tests/unit/test_listen_finalization_cloud_tasks.py`
covers both ordinary retries and dispatch generation changes.
