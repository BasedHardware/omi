# Staged tasks and Candidates

Python reference: `origin/main` at `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c`.

| Python route | Contract |
| --- | --- |
| GET /v1/staged-tasks | Merge all active legacy rows and pending compatibility Candidates before paging (`backend/routers/staged_tasks.py:86–174,317–325`). Hides a legacy row whose conversation is deleted, and a Candidate with no source left. |
| POST /v1/staged-tasks/migrate | Retired acknowledgement (`backend/routers/staged_tasks.py:470–473`). |
| POST /v1/staged-tasks/migrate-conversation-items | Inert migration receipt with validated query (`backend/routers/staged_tasks.py:476–497`). |
| POST /v1/action-items/restore-legacy-conversation-items | Inert restoration receipt with validated query (`backend/routers/staged_tasks.py:500–513`). |
| GET /v1/candidates | Generation-filtered page or bounded Suggested projection (`backend/routers/candidates.py:82–169,191–233`). Hides a Candidate with a deleted source and none left. |
| POST /v1/candidates/migrate-staged | Read-only legacy inventory (`backend/routers/candidates.py:236–254`, `backend/utils/task_intelligence/staged_migration.py:67–92`). |
| GET /v1/candidates/control | Project universal entitlement while preserving generation (`backend/routers/candidates.py:257–291`). |
| GET /v1/candidates/{candidate_id} | Same-generation point read (`backend/routers/candidates.py:334–340`). A Candidate with a deleted source and none left answers 404. |
| POST /v1/candidates/{candidate_id}/reject | Terminal decision and retry receipt (`backend/routers/candidates.py:363–379`). |
| POST /v1/candidates/{candidate_id}/expire | Terminal decision and retry receipt (`backend/routers/candidates.py:382–398`). |

## Implicit state

The control document at `users/{uid}/task_intelligence_control/state` defaults to generation zero when missing (`backend/database/task_intelligence_control.py:13–34`). A missing historical `completed` field means active (`backend/database/staged_tasks.py:114–141`). A terminal compatibility Candidate still suppresses the historical rows named in its evidence. Those rows remain physically present until explicit cleanup.

A control read costs one document plus the deletion fence. Candidate point reads add one document. Normal Candidate pages read the filtered ordered page and skipped prefix, plus lookahead. All three Candidate reads add one read per distinct legacy row named in evidence and one marker read per distinct source conversation, for the rows they would return, or for Suggested for its open rows. Staged projection reads both collections in pages of 500 and adds one marker read per distinct source conversation of its open legacy rows and of the pending Candidates it lists. Inventory reads legacy IDs after the supplied checkpoint. Inert endpoints perform no domain reads or writes. These counts exclude retries and the HTTP gate. Projection deliberately bypasses the Python compatibility caches in this draft.

## Deleted conversations

Go reads `deleted_conversations` in the snapshot that reads the rows. A failed marker read answers 503 `deletion_check_failed` with `Retry-After: 2`. A marker left by a merge counts as deleted.

- The sources of a Candidate are the conversations in `evidence_refs` and the legacy rows named there as `legacy-staged-<id>`, each with its own `conversation_id`. All four GETs hide a Candidate only when at least one source is deleted and none is left. A legacy row without a conversation to check still counts as a source. One that no longer exists does not.
- A legacy staged row is hidden when its `conversation_id` is deleted. This list pages after hiding, so its pages stay full. A row without `conversation_id` stays.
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

GET /v1/staged-tasks requires cache approval because Python can populate the compatibility projection. The three retired POSTs and the dry-run inventory have no application writes. Each collection scan stops at 5,000 physical rows, and so does the lookup of legacy rows named in evidence. If the result is still indeterminate the adapter returns 503 to avoid a partial sort or a missed suppression.

## Screen admission

GET /v1/screen-task/admission checks the stop flag and client build before looking up eligibility. A cache miss reads at most one completed action item. Redis stores the result for twelve hours. A failed document read yields a ten-minute positive cache entry. Losing that entry repeats the lookup. The response grants a 55-second lease and creates no durable task.
