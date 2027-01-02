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

A control read costs one document plus the deletion fence. Candidate point reads add one document. Normal Candidate pages read the filtered ordered page and skipped prefix, plus lookahead. All three Candidate reads add one read per distinct legacy row named in evidence and the source reads below, for the rows they would return, or for Suggested for its open rows. Staged projection reads both collections in pages of 500, each up to 5,000 rows and a one-row probe, and adds the source reads of its open legacy rows and of the pending Candidates it lists. The source reads are one marker and at most one masked row per distinct source conversation, per merge target on its chain (at most 16), per recording behind a V3 card and per conversation a card claims, plus one marker per conversation that shares a recording. An untrusted capture adds one read of the owner document. Nothing is read twice for one request. Inventory reads legacy IDs after the supplied checkpoint. Inert endpoints perform no domain reads or writes. These counts exclude retries and the HTTP gate. Projection deliberately bypasses the Python compatibility caches in this draft.

## Deleted and withheld conversations

Go reads `deleted_conversations` and the conversations themselves in the snapshot that reads the rows. A failed read answers 503 `deletion_check_failed` with `Retry-After: 2`. The rules follow `backend/utils/action_item_visibility.py`. A conversation is deleted when it has a marker. It is withheld when its row is deleted, quarantined, withdrawn, partly cut, recovered without a readable transcript or belongs elsewhere. A capture with an untrusted clock is withheld when it started before its device was paired. A merged row without a marker has the state of the row it was merged into.

A V3 card is withheld when a recording behind it is missing, deleted, withdrawn, locked or malformed, does not name the card, or lost time inside it. It is also withheld when its own claims name a conversation that is deleted or withdrawn. Python checks only the marker there. Two checks of `read_card` are not ported. Python compares removed time with each transcript line, which can run past the end of its card. It also checks the ordinary conversations that a mixed merge took speech from, and nearby synced copies.

- The sources of a Candidate are the conversations in `evidence_refs` and the legacy rows named there as `legacy-staged-<id>`, each with its own `conversation_id`. A marker left by a merge keeps the evidence, as in `task_visible`. A merged row without a marker keeps it only while its merge target is visible. All four GETs hide a Candidate when all its sources are deleted. A screen capture counts as a source beside a deleted conversation, which Python does not do. A legacy row without a conversation to check still counts as a source. One that no longer exists does not.
- GET /v1/staged-tasks and promotion hide a Candidate when the first conversation it cites, the one it quotes, is withheld or locked. A later one that is only withheld or locked still counts as a source there. The three Candidate GETs answer all the evidence, so any withheld or locked conversation hides it there, as in `get_candidate`.
- A legacy staged row is hidden when its `conversation_id` has any marker, is withheld or names no conversation. Its other conversation references are checked too. A locked one shows 70 characters. This list pages after hiding, so its pages stay full. A row with no conversation source stays.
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

GET /v1/staged-tasks requires cache approval because Python can populate the compatibility projection. The three retired POSTs and the dry-run inventory have no application writes. GET /v1/staged-tasks has no rate limit, so Go reads at most 5,000 rows of each collection and answers 503 past that, where Python reads to the end. Exactly 5,000 rows answer, because one more row is probed. No filter can leave closed rows out: old staged rows have no `completed` field, and a closed Candidate still suppresses the rows it stands for. Promotion reads both collections to the end, as Python does. Of a closed row Go keeps only its IDs. The Candidate page, the attention override scan and the lookup of legacy rows named in evidence stop at 5,000 physical rows. If there are more the adapter returns 503 to avoid a partial sort or a missed suppression.
