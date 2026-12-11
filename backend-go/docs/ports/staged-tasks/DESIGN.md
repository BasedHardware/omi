# Staged tasks and Candidates

Base: `cb8d679e2d48898016d15ca0f98250a8a696b72d`.

| Python route | Contract |
| --- | --- |
| POST /v1/staged-tasks | Synthetic historical identity, canonical creation, staged projection (`backend/routers/staged_tasks.py:265–314`). |
| GET /v1/staged-tasks | Merge all active legacy rows and pending compatibility Candidates before paging (`backend/routers/staged_tasks.py:86–174,317–325`). |
| DELETE /v1/staged-tasks | Reject pending Candidates and retire legacy rows after canonical decisions (`backend/routers/staged_tasks.py:328–370`). |
| DELETE /v1/staged-tasks/{task_id} | Idempotent rejection and retirement (`backend/routers/staged_tasks.py:373–398`). |
| PATCH /v1/staged-tasks/batch-scores | Materialize on demand and update pending scores (`backend/routers/staged_tasks.py:401–431`). |
| POST /v1/staged-tasks/promote | Select first projected item, or return empty receipt (`backend/routers/staged_tasks.py:434–444`). |
| POST /v1/staged-tasks/{task_id}/promote | Accept, read resultant task, then retire legacy rows (`backend/routers/staged_tasks.py:238–262,447–467`). |
| POST /v1/staged-tasks/migrate | Retired acknowledgement (`backend/routers/staged_tasks.py:470–473`). |
| POST /v1/staged-tasks/migrate-conversation-items | Inert migration receipt with validated query (`backend/routers/staged_tasks.py:476–497`). |
| POST /v1/action-items/restore-legacy-conversation-items | Inert restoration receipt with validated query (`backend/routers/staged_tasks.py:500–513`). |
| POST /v1/candidates | Header-gated canonical creation (`backend/routers/candidates.py:40–57,172–188`). |
| GET /v1/candidates | Generation-filtered page or bounded Suggested projection (`backend/routers/candidates.py:82–169,191–233`). |
| POST /v1/candidates/migrate-staged | Read-only legacy inventory (`backend/routers/candidates.py:236–254`, `backend/utils/task_intelligence/staged_migration.py:67–92`). |
| GET /v1/candidates/control | Project universal entitlement while preserving generation (`backend/routers/candidates.py:257–291`). |
| GET /v1/candidates/{candidate_id} | Same-generation point read (`backend/routers/candidates.py:334–340`). |
| POST /v1/candidates/{candidate_id}/accept | Resolve Candidate, optionally linking a summary item (`backend/routers/candidates.py:343–360`). |
| POST /v1/candidates/{candidate_id}/reject | Terminal decision and retry receipt (`backend/routers/candidates.py:363–379`). |
| POST /v1/candidates/{candidate_id}/expire | Terminal decision and retry receipt (`backend/routers/candidates.py:382–398`). |

## Implicit state

The control document at `users/{uid}/task_intelligence_control/state` defaults to generation zero when missing (`backend/database/task_intelligence_control.py:13–34`). A missing historical `completed` field means active (`backend/database/staged_tasks.py:114–141`). A terminal compatibility Candidate still suppresses the historical rows named in its evidence. Those rows remain physically present until explicit cleanup.

A control read costs one document plus the deletion fence. Candidate point reads add one document. Normal Candidate pages read the filtered ordered page and skipped prefix, plus lookahead. Staged projection reads both collections in pages of 500. Inventory reads legacy IDs after the supplied checkpoint. Inert endpoints perform no domain reads or writes. These counts exclude retries and the HTTP gate. Projection deliberately bypasses the Python compatibility caches in this draft.

## Crash and race table

| Event | Required outcome |
| --- | --- |
| Deletion begins before a read | Fenced read refuses the request. |
| Generation changes during projection | Control and rows come from a single Firestore transaction snapshot. |
| Resolution wins before another decision | Consult the stored terminal state and return a replay or conflict. |
| Crash after canonical decision before legacy cleanup | Candidate evidence hides the legacy row and the retry can retire it. |
| Crash during promotion | Task write and terminal decision require a shared commitment and an owner-approved effects path. |

## Scope remaining on Python

POST /v1/candidates/integrations/drain and POST /v1/candidates/from-conversation stay Python (`backend/routers/candidates.py:294–331`). Task integrations (16 routes, OAuth) and recommendations (8 routes, LLM) are Wave 4 / U-08b.

The draft has no production registration. See [Captain requests](requests/integration.md) for outstanding wiring and parity ownership.

## Draft coverage

This draft implements the eight read and retired endpoints above. Suggested reads a raw sample of at most 500 Candidates and pages active attention overrides in the same fenced snapshot (`backend/routers/candidates.py:200–225`, `backend/database/task_recommendations.py:581–597`). The remaining ten mutation routes need the mixed-version write and effects contracts in the Captain request.
