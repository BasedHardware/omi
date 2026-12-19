# devtail

Dark HTTP unit. No production mount, jobs, migrations or service clients. Paths below refer to backend/routers at a9406ce70cd84046cde248a2ff0aea60c95b3a4b. Citations point to the handler definition.

## Route audit

Compared the Python AST decorators against git show of developer/unit.go and developer/reads.go on origin/lane/cloud-w6-wave4-part-a (318c9da1ee38ff3b9f8549b19d9f7a304c1c1126), and mcpoauth/unit.go on origin/lane/cloud-w8-gp-mcp-oauth (da0e355c72d9afd42dd5bd52794801f425334034), under backend-go/internal/api. Expanded userPath before comparing method and path. Of 41 pairs, 16 match gp-34-developer-api and 4 match gp-mcp-oauth. Two MCP GETs already occur in both. Their union owns 18 pairs. Four processing routes run QA or full conversation processing (developer.py:1451, :1693, :2090, :2348, :2558, :2634). The remaining 19 have zero intersections with either branch. TestRouteInventory checks that exact set including uniqueness. The literal conversation search path must take precedence over the gp-34 detail wildcard.

| Method | Path | Python | Owner |
| --- | --- | --- | --- |
| GET | `/v1/dev/user/memories` | developer.py:422 | gp-34 |
| GET | `/v1/dev/user/memories/vector/search` | developer.py:496 | devtail |
| POST | `/v1/dev/user/memories` | developer.py:559 | devtail |
| POST | `/v1/dev/user/memories/batch` | developer.py:635 | devtail |
| DELETE | `/v1/dev/user/memories/{memory_id}` | developer.py:723 | devtail |
| PATCH | `/v1/dev/user/memories/{memory_id}` | developer.py:759 | devtail |
| GET | `/v1/dev/user/action-items` | developer.py:886 | gp-34 |
| POST | `/v1/dev/user/action-items` | developer.py:944 | devtail |
| POST | `/v1/dev/user/action-items/batch` | developer.py:992 | devtail |
| DELETE | `/v1/dev/user/action-items/{action_item_id}` | developer.py:1052 | devtail |
| PATCH | `/v1/dev/user/action-items/{action_item_id}` | developer.py:1078 | devtail |
| GET | `/v1/dev/user/daily-summaries` | developer.py:1274 | gp-34 |
| GET | `/v1/dev/user/daily-summaries/{summary_id}` | developer.py:1318 | gp-34 |
| GET | `/v1/dev/user/folders` | developer.py:1359 | gp-34 |
| POST | `/v1/dev/user/ask` | developer.py:1451 | processing |
| GET | `/v1/dev/user/conversations` | developer.py:1510 | gp-34 |
| POST | `/v1/dev/user/conversations` | developer.py:1693 | processing |
| GET | `/v1/dev/user/conversations/{conversation_id}` | developer.py:1771 | gp-34 |
| POST | `/v1/conversations/from-segments` | developer.py:2558 | processing |
| POST | `/v1/dev/user/conversations/from-segments` | developer.py:2634 | processing |
| DELETE | `/v1/dev/user/conversations/{conversation_id}` | developer.py:2706 | devtail |
| PATCH | `/v1/dev/user/conversations/{conversation_id}` | developer.py:2750 | devtail |
| GET | `/v1/dev/user/goals` | developer.py:2885 | gp-34 |
| GET | `/v1/dev/user/goals/{goal_id}` | developer.py:2910 | gp-34 |
| POST | `/v1/dev/user/goals` | developer.py:2943 | devtail |
| PATCH | `/v1/dev/user/goals/{goal_id}` | developer.py:2983 | devtail |
| PATCH | `/v1/dev/user/goals/{goal_id}/progress` | developer.py:3021 | devtail |
| GET | `/v1/dev/user/goals/{goal_id}/history` | developer.py:3046 | gp-34 |
| DELETE | `/v1/dev/user/goals/{goal_id}` | developer.py:3067 | devtail |
| GET | `/v1/dev/user/conversations/search` | developer_read.py:83 | devtail |
| GET | `/v1/dev/user/memories/search` | developer_read.py:125 | devtail |
| GET | `/v1/dev/user/people` | developer_read.py:145 | gp-34 |
| GET | `/v1/dev/user/profile` | developer_read.py:159 | gp-34 |
| GET | `/v1/dev/user/screen-activity` | developer_read.py:172 | gp-34 |
| GET | `/v1/mcp/keys` | api_key_management.py:34 | gp-34-developer-api |
| GET | `/v1/mcp/keys/scopes` | api_key_management.py:47 | gp-34-developer-api |
| POST | `/v1/mcp/keys` | api_key_management.py:59 | gp-mcp-oauth |
| DELETE | `/v1/mcp/keys/{key_id}` | api_key_management.py:85 | gp-mcp-oauth |
| GET | `/v1/dev/keys` | api_key_management.py:101 | gp-34 |
| POST | `/v1/dev/keys` | api_key_management.py:114 | devtail |
| DELETE | `/v1/dev/keys/{key_id}` | api_key_management.py:155 | devtail |

## Implicit state

The shell authenticates Firebase or admin UID for keys and developer credentials for data. The gp-34 authenticator supplies dev:{uid}:developer_api:{key_id} in RateKey. Nil scopes default to legacy reads, empty scopes grant nothing (backend/utils/scopes.py:35–50). Each memory access checks the server-owned grant in users/{uid}/memory_control/app_key_memory_grants. No key ID comes from the request body. All reads and writes use the caller tenant, including ownership checks for the root dev_api_keys collection.

Clock and service ports are injected. Tests mount the shell with a synthetic authenticated principal, local Firestore and Redis, and recording external ports. They exercise authorization after authentication. Production bearer verification belongs to gp-34.

## Side-effect ledger

| Area | Reads and writes | External effects |
| --- | --- | --- |
| Keys | Generate 16 random bytes, hash the hex secret with SHA-256, return the bearer once. Create key and merge grant atomically. Delete only for owner. | Confirm permanent Redis api_key:revoked:dev marker before deleting dev_api_key cache and committing removal. See backend/utils/dev_api_keys.py:6–22, backend/database/dev_api_key.py:70–122 and :167–190, backend/database/api_key_cache.py:39–78, backend/database/memory_app_key_grants.py:134–174. |
| Memories | Check read or write grant, mutate memory_items with promotion metadata and revision. Delete replaces content with a tombstone. Batch limit 25. | Category hook for missing category. Capture IDs and public persona refresh after insert. No direct vector upsert or delete (developer.py:559–842). |
| Actions | Create, patch or delete action_items. Explicit null clears due_at. Limit 50. Locked rows return 402. | Bump ail:ver with seven-day TTL. FCM on dated creates, edits and cancellations (developer.py:944–1140, backend/database/action_items_cache.py:102–122). |
| Conversations | Read folder, lock and deletion state. Update structured title and discard flag. Commit content-free deleted_conversations marker and remove document together. | GCS evidence cleanup, then summary and transcript vector deletion (developer.py:2706–2788, backend/database/conversation_tombstones.py:76–85). |
| Goals | Create with task account generation, update metrics, append progress event and local-day goal_history atomically, abandon on delete. | None (developer.py:2791–3078). |
| Searches | Check marker and grants before index lookup and again when resolving IDs. Project bounded live documents only. Memory limit 20. | Injected index supplies ranked IDs, scores and coverage. No transcript search (developer_read.py:83–143, developer.py:496–557). |

## Crash and race table

| Interleaving | Result |
| --- | --- |
| Account deletion starts during mutation | Firestore retries if the marker changes. Refusal commits no tenant change. |
| Revocation marker or purge fails | Return 503 and retain key and grant. A written marker remains effective. Retrying is safe. |
| Concurrent grant mutation | Transactional grant removal retries on change. Creation merges only the new entry. |
| Index returns a stale ID | Tenant lookup skips absent, locked or deleted rows. A memory grant revoked during lookup refuses the result. |
| Batch fails before commit | No partial rows or post-commit notifications. |
| Process dies after commit | Retry DELETE to resume pending conversation cleanup or action cancellation. Ports must deduplicate by the saved operation ID. Cache failures cannot prevent cancellation. No background worker runs. |
| Create replay | The tenant transaction stores a request digest, ordered row IDs and an operation ID in `dev_create_receipts`. An Idempotency-Key scopes replay to the credential and route. Action-item receipts and operation IDs also include the current task generation. Replay rejects rows from other generations. Changed keyed input returns 409. Without a key, identical creates coalesce while effects are pending for up to five minutes from creation. A later create replaces the expired receipt atomically. Retries read the current authorized rows and refuse deleted or locked rows. |

## Limits before activation

This isolated slice implements the direct Firestore mutations. It does not reproduce the full Python memory ledger, evidence graph, deduplication or historical-memory migration, conversation restore recording debt, batch purge fanout, action proactivity purge, or Python process-local developer cache invalidation. Search projection omits participant resolution and derived evidence confidence. The shell exposes named query lookup only, so unknown query names cannot be enumerated. Validation is stricter on some scalar coercions and timestamps, and some 422 details differ. Custom Redis buckets match gp-34 subjects, including the shared conversation read budget and memory create burst ceiling. Plan limits and rollout fences need admission wiring. External implementations, production authentication, privacy parity review and reconciliation remain prerequisites to activation.
