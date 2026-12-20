# searchtools

Dark unit on `e3483f333da3`. Only the test kit mounts it. No binary, platform change, queue, SQL, migration or deployment configuration belongs to this port.

## Route inventory

Locations below are relative to `backend/routers/`. Mounts in `backend/app_roles.py:230,279,285-286,300` add no path prefix. The first 15 routes use a Firebase tenant with the deletion gate enforced.

| Method | Pattern | Python decorator |
| --- | --- | --- |
| GET | `/v1/search/overview` | `search.py:64` |
| GET | `/v1/tools/conversations` | `tools.py:157` |
| POST | `/v1/tools/conversations/search` | `tools.py:179` |
| POST | `/v1/tools/conversations/search-chunks` | `tools.py:226` |
| GET | `/v1/tools/memories` | `tools.py:259` |
| POST | `/v1/tools/memories/search` | `tools.py:289` |
| GET | `/v1/tools/action-items` | `tools.py:313` |
| POST | `/v1/tools/action-items` | `tools.py:341` |
| PATCH | `/v1/tools/action-items/{action_item_id}` | `tools.py:355` |
| POST | `/v1/tools/calendar-events` | `tools.py:374` |
| GET | `/v1/agent/tools` | `agent_tools.py:64` |
| POST | `/v1/agent/execute-tool` | `agent_tools.py:109` |
| GET | `/memory/search` | `memory_product.py:115` |
| GET | `/memory/vector/search` | `memory_product.py:176` |
| GET | `/memory/archive/search` | `memory_product.py:232` |
| POST | `/v1/notification` | `notifications.py:83` |
| POST | `/v1/integrations/notification` | `notifications.py:97` |

## De-duplication

Read `origin/lane/cloud-w6-bundle-d4-batch3-and-4` at `127e30db8451` with `git show`. Expanding the prefix in `backend-go/internal/api/usernotifications/routes.go:38-71` gives eight pairs. Two occur among the 19 Python decorators, `POST /v1/users/fcm-token` (`notifications.py:35`) and `PUT /v1/users/time-zone` (`notifications.py:65`). Both stay with usernotifications. The other six are GET and PATCH for notification-settings, mentor-notification-settings and daily-summary-settings under `/v1/users/`. The difference matches the 17 registrations above exactly. The intersection is empty. `TestInventory` pins all eight exclusions and checks uniqueness.

## Implicit state

- The caller supplies the clock, connections, credential snapshot and service ports. Handlers get tenant identity from `apix.Call`. The test kit supplies only synthetic credentials. Production callers would need to supply every service and keep the app key snapshot current.
- `backend/utils/rate_limit_config.py:164,178-179` assigns separate hourly UID buckets to agent execution (120), tool search (60) and mutation (60). The shell owns these counters. Tests use the kit limiter for those policies. Integration quota uses real Redis.
- `search.py:28-61,86-129` degrades failed counts independently to null and failed folder scans to an empty list. The adapter uses a single fenced read snapshot, ordered folders and aggregation counts. It subtracts deleted and recording overlaps for starred and folder counts, includes discarded geolocated rows and counts active canonical memories before falling back to legacy. See `backend/database/conversations.py:2877-2951` and `backend/database/memories.py:840-865`.
- `tools.py:48-152,201-253,278-307` defines validation, citations and text boundaries. Chunk citations collapse whitespace, clip by rune and keep the first chunk per parent. Incomplete untrusted memory evidence loses both text and sources per `backend/utils/retrieval/tool_result_boundaries.py:9-46`. The agent registry removes internal config from schemas and arguments, degrades to core on app discovery failure and redacts invocation exceptions (`agent_tools.py:41-95,125-173`).
- `memory_product.py:134-173,192-229,252-283` uses the released default view, explicit Archive consent plus grant, and a projection commit for vector retrieval. The adapter checks the global kill switch through an injected single-document reader (the platform global allowlist excludes memory_control, and a missing reader denies access) before fenced user state, validates UID, schema, generation and grants, and preserves universal defaults for absent grants (`backend/utils/memory/default_read_rollout.py:110-147,187-313`). Client input cannot select a vector callback. Only the authoritative service can turn candidates into returned records.
- Direct pushes use the shell admin comparer and a separate target marker read because the service principal has no tenant. Integration admission uses the bounded body and bearer header in the route verifier. It strips the optional `sk_` prefix, checks the app-bound SHA-256 digest (`backend/utils/apps.py:1165-1170`), and binds both recipient and app to the principal. Availability precedes Redis membership (`backend/database/redis_db.py:385`).

## Side-effect ledger

| Operation | Reads and durable effects | Boundary |
| --- | --- | --- |
| Overview and task list | Firestore tenant metadata, counts, timezone and projected task fields | Read-only transactions. No folder initialization |
| Conversation and memory tools | Tenant list, transcript and semantic text services | Retrieval and Vectors ports own visibility, decryption and hydration |
| Task create and patch | Fenced Firestore create or merge, optional source read and lock check | Post-commit AfterTask hook for push and reminder reconciliation per `backend/utils/retrieval/tool_services/action_items.py:167-332` |
| Calendar and agent | Principal-scoped core and installed app discovery, potentially mutating invocation | Agents port. Unknown names return 404 |
| Default and Archive | Global gate, tenant control, authorized product projections | Memory port owns released mixed-origin reads and Archive filtering |
| Vector | Same gates, candidate lookup, authoritative hydration and conditional repair outbox | Vectors and Memory ports. Declared mutation even for GET |
| Admin push | Target marker and direct delivery | Notifications port |
| Integration push | Available manifest, installed set and one atomic Redis reservation, then push and optional chat | `notifications.py:121-172` and `backend/utils/notification_dispatch.py:205-238`. Main chat gets the app name prefix |

## Crash and race table

| Interleaving | Outcome |
| --- | --- |
| Marker appears after admission | Firestore transaction checks it again. A blocked transaction writes nothing. Admin and integration dispatch check the target before sending. External delivery must recheck at send time because it cannot commit atomically with a marker |
| Task callback retries | Source and task state are reread in the transaction. Only the committed write signals AfterTask. The operation id determines the create key. A repeated key cannot overwrite an existing task |
| Crash after task commit | The task persists. Best-effort reminder or notification may be lost |
| Concurrent app pushes | Lua reserves up to ten per UTC hour per app and user. Denials do not increment. A crash after reservation can consume a slot without sending |
| Crash after push | Chat may be absent. No exactly-once guarantee spans Redis, delivery and chat |
| Missing capability or stale vector | Missing authorization prevents lookup. Hydration must enforce commit, generation, lifecycle and access before exposing content or scheduling repairs |

## Verification and limits

Run `scripts/with-firestore.sh scripts/with-redis.sh go test -race -count=1 ./internal/api/searchtools ./internal/adapters/searchtoolsstore` from backend-go. With only Firestore running and `REDIS_TEST_ADDR=""` the integration quota test skips. The HTTP kit mounts the real unit. External services use deterministic test implementations. No production provider is wired.

The unit uses a 1 MiB request cap, the shell admin header conventions and Go JSON and RFC3339 decoding. Python coercions and validation messages can differ. Task lists use a bounded 2,000-document scan with local sorting and filtering. Very large accounts can yield different pages. The overview omits transient bridge visibility adjustments. Full retrieval, projection, vector repair, chat and delivery service implementations and their parity tests remain dependencies before any live mount.
