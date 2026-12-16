# reviewworktail

Dark HTTP unit at base `e3483f333da3`. No binary registration, jobs, migrations or production clients. The route citations below refer to decorators in that revision. The handler follows each decorator.

## Route inventory

| Method | Pattern | Python |
| --- | --- | --- |
| GET | `/v1/review/items` | `backend/routers/review.py:73` |
| POST | `/v1/review/items/{item_id}/answer` | `backend/routers/review.py:78` |
| GET | `/v2/review/items` | `backend/routers/review.py:85` |
| POST | `/v2/review/items/{item_id}/answer` | `backend/routers/review.py:90` |
| POST | `/v1/review/open-loops/{date}/{card_id}/answer` | `backend/routers/review.py:155` |
| POST | `/v1/review/changes/{change_id}/undo` | `backend/routers/review.py:178` |
| POST | `/v1/review/changes/{change_id}/redo` | `backend/routers/review.py:183` |
| GET | `/v1/entities/{entity_id}/page` | `backend/routers/review.py:193` |
| POST | `/v1/entities/{entity_id}/corrections` | `backend/routers/review.py:198` |
| GET | `/v1/conversations/{conversation_id}/entities` | `backend/routers/review.py:204` |
| POST | `/v1/staged-tasks` | `backend/routers/staged_tasks.py:284` |
| DELETE | `/v1/staged-tasks` | `backend/routers/staged_tasks.py:328` |
| DELETE | `/v1/staged-tasks/{task_id}` | `backend/routers/staged_tasks.py:373` |
| PATCH | `/v1/staged-tasks/batch-scores` | `backend/routers/staged_tasks.py:401` |
| POST | `/v1/staged-tasks/promote` | `backend/routers/staged_tasks.py:434` |
| POST | `/v1/staged-tasks/{task_id}/promote` | `backend/routers/staged_tasks.py:447` |
| POST | `/v1/candidates` | `backend/routers/candidates.py:172` |
| POST | `/v1/candidates/integrations/drain` | `backend/routers/candidates.py:294` |
| POST | `/v1/candidates/from-conversation` | `backend/routers/candidates.py:310` |
| POST | `/v1/candidates/{candidate_id}/accept` | `backend/routers/candidates.py:343` |
| GET | `/v1/pending-work` | `backend/routers/pending_work.py:37` |
| POST | `/v1/attention-items/retry-all` | `backend/routers/pending_work.py:131` |
| POST | `/v1/attention-items/{item_id}/retry` | `backend/routers/pending_work.py:201` |
| POST | `/v1/work-intents` | `backend/routers/workstreams.py:61` |
| GET | `/v1/workstreams/{workstream_id}` | `backend/routers/workstreams.py:89` |
| POST | `/v1/workflow-migrations/task-goal-links` | `backend/routers/workstreams.py:289` |

## Collision audit

Compared the 50 decorators with production Go registrations via `git show <ref>:backend-go/internal/api/<unit>/<file>.go` and `git grep` across backend-go, expanding path constants and the resolution action suffix. Keys include method and path, with parameter names normalized. Wave 6 is `origin/lane/cloud-w6-bundle-d4-batch3-and-4` at `127e30db8451`. Main is `origin/main` at `a9917525c4fe`. Its cmd/apid allowlist mentions candidates/control, already excluded. The base has no additional owners. The following 24 routes remain with their existing units. All paths below start with /v1/.

| Wave 6 unit and files | Existing method and relative path | Count |
| --- | --- | ---: |
| review/unit.go, changes.go | GET entities, review/open-loops, review/changes | 3 |
| stagedtasks/unit.go | GET staged-tasks, POST staged-tasks/migrate, POST staged-tasks/migrate-conversation-items, POST action-items/restore-legacy-conversation-items | 4 |
| stagedtasks/unit.go, resolution.go | GET candidates, candidates/control, candidates/{candidate_id}, POST candidates/migrate-staged, candidates/{candidate_id}/reject, candidates/{candidate_id}/expire | 6 |
| workstreams/attention.go | GET attention-items, POST attention-items/seen, attention-items/{item_id}/dismiss | 3 |
| workstreams/workstream.go, events.go, artifacts.go, checkpoints.go | PATCH workstreams/{workstream_id}, GET and POST its events and artifacts, PATCH artifacts/{artifact_id}/status, PUT checkpoints/{runtime_id}, GET checkpoints | 8 |

The remainder is 10 + 6 + 4 + 3 + 3 = 26 registrations, with zero shared keys. POST accept is separate from reject and expire. GET detail is separate from PATCH.

## Implicit state

The shell authenticates the Firebase or admin-key owner and enforces deletion. Store paths always start at the call tenant. Every transaction reads the deletion marker via docstore.Fenced. Candidate writes and workflow mutations compare X-Account-Generation to task_intelligence_control/state inside the transaction. Staging obtains that generation internally. Review read and write buckets are 120 and 30 per hour per uid (backend/utils/rate_limit_config.py:158–159). Explicit feature inputs default off. The injected clock supplies UTC days and lease times. Review fields use per-user encrypted JSON, loop data uses encrypted hex of zlib JSON. Redis is a projection and invalidation dependency only.

## Side-effect ledger

| Surface | Durable effects and calls | Python anchors |
| --- | --- | --- |
| Review items | Rank offers, encrypt evidence, reserve up to three answers per UTC day. Task decisions use the candidate transaction. Other decisions call Resolve with an operation identity after reservation. | backend/utils/review.py:47,147,188,213 and backend/database/review_store.py:231,253,286,363 |
| Open loops | Transition a pending card and update its linked loop atomically. Strongly named model links alone can request best-effort task completion and reminder reconciliation. | backend/utils/open_loops/service.py:138,191,243 |
| Journal | Check 30-day window, generation and expected field presence. Restore whitelisted fields and change flag together. Undo writes suppression. | backend/database/review_changes.py:319,362,392,475 |
| Entity pages | Follow redirects, project owner references and pending offers. Facts and correction ledger use injected ports. | backend/utils/entity_pages.py:36,100,259,273,421 |
| Staging | Canonical candidates shadow legacy rows. Mutating a historical item materializes it. A terminal decision retires the original. Rotate Redis compatibility and promotion versions after commit. | backend/routers/staged_tasks.py:50,140,195,225 and backend/database/staged_promote_cache.py:68 |
| Candidates | Persist request aliases, pending claims, tasks and integration outbox. Preparation verifies summary identity. Acceptance may link the selected row. Drain asks Schedule for idempotent dispatch. | backend/database/candidates.py:110,537,982,1088 and backend/database/summary_task_links.py:38,92 |
| Processing | Retire resolved attention, read owner Redis sync index, prune stale entries. Reserve claims, attempts, key pins and batch receipts. Reprocess owns all paid work. | backend/database/processing_attention.py:93,192,279,426,462 and backend/routers/pending_work.py:68,131 |
| Workflows | Create or reuse a thread with an initial event and linked task. RefreshIndex follows commit. Project newest 100 events. Import stores a replayable report. | backend/database/workstreams.py:585,1248,1334,1394,1480 |

## Crash and race table

| Boundary | Durable state and retry |
| --- | --- |
| Firestore conflict or deletion | Writes are buffered until reads complete. A retry rebuilds the transaction. The marker refuses deletion races. |
| Review application interrupted | Applying blocks a second decision. A returned failure releases the slot. An identical completed answer replays without another effect. |
| Candidate acceptance or promotion replay | The owner, generation and candidate determine the task. Accepted records reuse the result. Redis failure after commit can leave an old version until invalidation or expiry. |
| Dispatch or index refresh interrupted | Outbox or intent receipt survives. Dispatchers must deduplicate by owner, generation and candidate. Refresh must be idempotent. |
| Retry lease lost | Only the current in-progress operation can finish. A new key may replace a 30-minute expired attempt. Key pins retain old results. Batch receipts preserve reservation-time states. |
| Import replay | One transaction commits the report and task links. Changed content under the same key conflicts. |

## Dark integration limits

No implementation of an external service is wired. Sources must enforce visibility for speaker prompts and canonical memory. Effects must fence writes, enforce enrollment and deduplicate operations. This unit uses deployment-level enrollment inputs, UTC loop days, and the default pending-work projection. The Home step projection covers stored processing, merging, transcription deadlines and summary debt. Full legacy noise and repair-window policy and the Python ledger's downstream telemetry need integration before activation. Specialized memory, entity merge and transcript journals go through ReverseJournal, which must recheck the window and current target before mutation. The generic journal refuses unsupported patches. Candidate semantic hashing, wire defaults and validation error details are local implementations. Verify cross-runtime receipt and cache compatibility before sharing writers. Transaction scans page in groups of 500 but can exceed production transaction limits on large accounts. No production rollout is implied by emulator results.
