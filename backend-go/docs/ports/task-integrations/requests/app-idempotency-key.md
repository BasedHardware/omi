# Request: send `Idempotency-Key` on task export

To: the app and desktop owners. From: `gp-38-tasks-ecosystem`. Status: open.

`createTaskViaIntegration` (`app/lib/backend/http/api/task_integrations.dart:131-159`) sends no idempotency key. `makeApiCall` retries once by default, including on server errors (`app/lib/backend/http/shared.dart:644-645,692`). A retry after the provider accepted the create therefore adds a second task in the user's Todoist, Asana, Google Tasks or ClickUp.

Ask: send `Idempotency-Key: <uuid per user action>` on `POST /v1/task-integrations/{app_key}/tasks`, reusing it on every retry of the same action. Go honours the key (DESIGN §2). Python ignores unknown headers, so the change is safe to ship before the Go route serves. Python can adopt the same receipt independently.
