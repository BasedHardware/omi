# Staged tasks and Candidates

Python reference: `origin/main` at `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c`.

| Python route | Contract |
| --- | --- |
| GET /v1/staged-tasks | Merge all active legacy rows and pending compatibility Candidates before paging (`backend/routers/staged_tasks.py:86–174,317–325`). Hides a legacy row whose conversation is deleted. |
| POST /v1/staged-tasks/migrate | Retired acknowledgement (`backend/routers/staged_tasks.py:470–473`). |
| POST /v1/staged-tasks/migrate-conversation-items | Inert migration receipt with validated query (`backend/routers/staged_tasks.py:476–497`). |
| POST /v1/action-items/restore-legacy-conversation-items | Inert restoration receipt with validated query (`backend/routers/staged_tasks.py:500–513`). |
| GET /v1/candidates | Generation-filtered page or bounded Suggested projection (`backend/routers/candidates.py:82–169,191–233`). Hides a Candidate whose conversations are all deleted. |
| POST /v1/candidates/migrate-staged | Read-only legacy inventory (`backend/routers/candidates.py:236–254`, `backend/utils/task_intelligence/staged_migration.py:67–92`). |
| GET /v1/candidates/control | Project universal entitlement while preserving generation (`backend/routers/candidates.py:257–291`). |
| GET /v1/candidates/{candidate_id} | Same-generation point read (`backend/routers/candidates.py:334–340`). A Candidate whose conversations are all deleted answers 404. |
| POST /v1/candidates/{candidate_id}/reject | Terminal decision and retry receipt (`backend/routers/candidates.py:363–379`). |
| POST /v1/candidates/{candidate_id}/expire | Terminal decision and retry receipt (`backend/routers/candidates.py:382–398`). |

## Implicit state

The control document at `users/{uid}/task_intelligence_control/state` defaults to generation zero when missing (`backend/database/task_intelligence_control.py:13–34`). A missing historical `completed` field means active (`backend/database/staged_tasks.py:114–141`). A terminal compatibility Candidate still suppresses the historical rows named in its evidence. Those rows remain physically present until explicit cleanup.

A control read costs one document plus the deletion fence. Candidate point reads add one document. Normal Candidate pages read the filtered ordered page and skipped prefix, plus lookahead. All three Candidate reads add one marker read per distinct conversation cited by the rows they would return, or for Suggested by its open rows. Staged projection reads both collections in pages of 500 and adds one marker read per distinct conversation of its open legacy rows. Inventory reads legacy IDs after the supplied checkpoint. Inert endpoints perform no domain reads or writes. These counts exclude retries and the HTTP gate. Projection deliberately bypasses the Python compatibility caches in this draft.

## Deleted conversations

Python has no check here. Go reads `deleted_conversations` in the snapshot that reads the rows, and a failed marker read fails the request. A marker left by a merge counts as deleted.

- A Candidate is hidden only when it cites at least one conversation in `evidence_refs` and every one is deleted. With one left, or with other evidence only, it stays.
- A legacy staged row is hidden when its `conversation_id` is deleted, together with the Candidate that stands for it, whose evidence names only the legacy row. This list pages after hiding, so its pages stay full. A row without `conversation_id` cannot be checked and stays.
- On the Candidate list `has_more` and offsets count stored rows, so a page with hidden rows is shorter and paging still reaches the rest.
- Suggested hides open rows only. An accepted, rejected or muted Candidate keeps suppressing its duplicates after its conversation is deleted.

## Crash and race table

| Event | Required outcome |
| --- | --- |
| Deletion begins before a read | Fenced read refuses the request. |
| Generation changes during projection | Control and rows come from a single Firestore transaction snapshot. |
| Resolution wins before another decision | Consult the stored terminal state and return a replay or conflict. |
| Crash after commit before response | Retry of the same decision replays the stored resolution time and deterministic receipt ID. |
| Promotion competes with resolution | An active claim with a live lease or a started mutation blocks the decision. |
| Cache invalidation interrupted | The Redis writer ticket keeps the promotion cache busy until confirmed release. |

## D4 routing

`Unit` exposes the first eight routes in the table. The four GETs, three retired acknowledgements and dry-run inventory POST perform no domain writes. Suggested reads up to 500 candidates and scans active attention overrides in the same fenced snapshot.

`WithResolution` adds only reject and expire. Both require X-Account-Generation. The transaction rechecks control, candidate generation, terminal status and claims before updating status, resolution reason, resolution time and expiry. Redis invalidates the Python compatibility and promotion caches. Neither route writes tasks.

All other routes remain on Python. This package does not register routes in apid. The Python-only offline control failure fixture is outside the production contract.

## Read-only admission and cost

GET /v1/staged-tasks requires cache approval because Python can populate the compatibility projection. The three retired POSTs and the dry-run inventory have no application writes. Each collection scan stops at 5,000 physical rows. If the result is still indeterminate the adapter returns 503 to avoid a partial sort or a missed suppression.
