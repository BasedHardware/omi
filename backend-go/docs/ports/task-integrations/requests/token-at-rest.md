# Request: decisions on token custody beyond parity

To: `gp-00-captain`, for routing to David (migration and access class). From: `gp-38-tasks-ecosystem`. Status: open.

The Go port keeps the stored bytes Python writes, because both runtimes read the same docs. Two changes are out of this lane's authority:

1. **Field-level encryption of `access_token`/`refresh_token`** in `users/{uid}/task_integrations/*`. Today they are stored without a crypt helper (`backend/database/users.py:2886-2903`). This needs a key-ref choice (no new secret; the existing per-uid `crypt.Codec` secret is the candidate), a Python dual-read first, then a backfill.
2. **Revocation at the provider** on disconnect (`DELETE /v1/task-integrations/{app_key}`) and on account deletion. Neither Python path revokes today. Google and Asana expose revoke endpoints; Todoist and ClickUp do not document one.

Recommendation: do (2) for Google and Asana in Python first, as it has a small blast radius. Do (1) only together with a G2 data-plane review.
