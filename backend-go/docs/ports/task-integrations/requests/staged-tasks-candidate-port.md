# Request: Candidate writer and point-read ports

To: `gp-31-staged-tasks`. From: `gp-38-tasks-ecosystem`. Status: open.

`POST /v1/task-intelligence/feedback` and `POST /v1/task-intelligence/outcomes` touch Candidates. They need these ports through `cmd/apid` wiring, with no import of `internal/api/stagedtasks` or its store:

1. `RejectPendingWithoutMutation(ctx, live, uid, candidateID, reason, generation)`. This mirrors `candidates_db.resolve_candidate_without_mutation`, and it is a no-op unless the Candidate is `pending` (`backend/utils/task_intelligence/recommendations.py:1070-1078`).
2. `CreateTaskCompletionCandidate(ctx, live, uid, taskID, feedbackID, generation) (candidateID)`. It uses idempotency key `already-handled:{feedback_id}`, evidence `external/{feedback_id}/canonical` and source surface `feedback` (`recommendations.py:1079-1101`). A replay returns the same id.
3. `GetCandidate(ctx, uid, candidateID)` returns `status`, `result_task_id` and `result_workstream_id`. It reads inside the caller's `FencedRead` snapshot (`backend/database/task_recommendations.py:650-662`).

Both writes must run under `docstore.Fenced` and the account generation.
