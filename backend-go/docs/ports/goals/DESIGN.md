# Goals and scores

| Go routes | Python contract at 07d5b4d3672e | Reads and writes |
| --- | --- | --- |
| GET current, all, canonical list and by ID | backend/routers/goals.py:46-71,369-380 | Active-index scan or all rows for history, one point read for by ID. Current picks among the oldest 100 active goals. |
| POST legacy and canonical create | backend/routers/goals.py:74-107, backend/database/goals.py:778-840 | Workflow control, then goal create. Canonical adds a receipt read and create. |
| POST and DELETE focus | backend/routers/goals.py:120-160, backend/database/goals.py:896-1013 | Control, receipt and goal, plus focused rows on POST. Up to two goal writes and one receipt. |
| POST lifecycle | backend/routers/goals.py:163-183, backend/database/goals.py:1015-1090 | Control, receipt and goal. Detach scans linked tasks and threads and writes fewer than 450 relationships in the same commit. |
| GET detail | backend/routers/goals.py:186-191, backend/database/workstreams.py:567-581 | Goal, linked tasks, up to 100 threads and 100 events. Tasks and events share one check of the conversations they cite, which hides them as in `backend/utils/action_item_visibility.py`. It reads one marker and at most one masked row per distinct cited conversation, merge target, recording behind a V3 card and conversation a card claims, plus one marker per conversation that shares a recording. An untrusted capture adds one read of the owner document. A conversation marked `hidden` or `suppressed` also hides them, which Python does not check. A failed read answers 503 where Python answers `incomplete`. |
| POST and GET progress events | backend/routers/goals.py:194-222, backend/database/goals.py:1092-1176,637-650 | POST reads control, goal, event and timezone, then commits event, goal and optional daily history. GET reads up to 500 events. |
| PATCH goal or progress, GET history, DELETE goal | backend/routers/goals.py:225-273, backend/database/goals.py:842-894,1178-1241,687-702 | One goal read and write for patch/delete, plus event and history writes for progress. History is a descending date scan capped at 365. |
| GET daily-score and scores | backend/routers/scores.py:16-31, backend/database/action_items.py:1179-1318 | Timezone and due-date scan for daily. Six aggregations and one deleted-row scan for scores. Weekly uses creation dates. |

Every operation also reads the account deletion fence. List scans page by document ID inside one snapshot so dateless legacy rows still participate. Timezone defaults to UTC. No route reads conversation views or invokes an LLM.

## Implicit state

Goal documents carry the status, active flag, focus rank, metric aliases and last event sequence. Workflow control and mutation receipts carry generation and retry authority. The timezone on the owner document determines the daily history key.

## Crash and race table

| State or interleaving | Exit |
| --- | --- |
| Missing control | Generation zero. A malformed or mismatched control cannot authorize a canonical write. |
| Legacy goal without canonical fields | Derive status and metric aliases from stored legacy fields. Responses supply inert numeric aliases for qualitative goals. |
| Timeout before commit or during a focus replacement/detach | Goal, relationship updates and receipt commit together. A retry with the same canonical key replays the result. |
| Same key, changed command | Conflict before mutation. Event replay checks the original proposal. |
| Concurrent progress | The goal document serializes sequence allocation. Metric and dated history are written in the event commit. |
| Deletion overlaps a read or write | The storage operation is fenced against the deletion marker. |
| Legacy write retry | Legacy calls have no client idempotency key. A repeated create or progress write can produce another row. |

## Subtract

- Goal suggestion, both advice routes and progress extraction stay Python (backend/routers/goals.py:276,283,296,331).
- Standalone advice, wrapped and knowledge graph units stay Python.

## Departures and integration

- Legacy metadata and metric patches read and write in one fenced transaction via the same goal document as canonical commands. Legacy progress computes its metric inside that transaction.
- Goal history discovers the timezone on metric writes inside the transaction. A missing or invalid zone uses UTC. An unavailable transactional read aborts the write.
- Python model validation messages and Go decode diagnostics can differ. The recorder must check status, issue structure and coercions before cutover.
- Linked task and workstream projections use field allowlists. Their full malformed-row behavior requires parity replay.

## D4 read-only mounting

ReadTenant scopes the goal and daily score queries. The combined scores endpoint
uses FencedRead because only Tx.CountChildren supports indexed aggregation.
It checks the tenant on each count and reads the deleted subset in the same snapshot.

Allow only the nine GET patterns below. Match the method and path together.
Route GET /v1/goals/suggest and GET /v1/goals/advice to Python before matching
the goal ID. GET /v1/goals/{goal_id}/advice and POST /v1/goals/extract-progress
also stay in Python.

| Method | Paths |
| --- | --- |
| GET | `/v1/goals`, `/v1/goals/all`, `/v1/goals/canonical/list`, `/v1/goals/{goal_id}`, `/v1/goals/{goal_id}/detail`, `/v1/goals/{goal_id}/history`, `/v1/goals/{goal_id}/progress-events`, `/v1/daily-score`, `/v1/scores` |

Exclude all nine mutations from the read-only mount.

| Method | Paths |
| --- | --- |
| POST | `/v1/goals`, `/v1/goals/canonical`, `/v1/goals/{goal_id}/focus`, `/v1/goals/{goal_id}/lifecycle`, `/v1/goals/{goal_id}/progress-events` |
| PATCH | `/v1/goals/{goal_id}`, `/v1/goals/{goal_id}/progress` |
| DELETE | `/v1/goals/{goal_id}`, `/v1/goals/{goal_id}/focus` |
