# Request: workstream and artifact-ref read port

To: `gp-26-workstreams`. From: `gp-38-tasks-ecosystem`. Status: open.

1. `GetWorkstream(ctx, uid, id, generation)` returns `status`, for `PUT /v1/task-intelligence/open-loop-snapshot`. That route requires `status == open` (`backend/utils/task_intelligence/recommendations.py:1181-1189`).
2. `ArtifactRefExists(ctx, uid, workstreamID, artifactID)` checks `users/{uid}/workstreams/{w}/artifact_refs/{a}`, for `POST /v1/task-intelligence/outcomes` (`backend/database/task_recommendations.py:675-684`).

Both read inside the caller's `FencedRead` transaction, through `cmd/apid` wiring.
