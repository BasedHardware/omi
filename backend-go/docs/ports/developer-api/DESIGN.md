# Developer API

DESIGN: Port the Developer API in two slices on one new authenticator. Slice 1 is the 17 Firestore-only reads. Slice 2 is the 16 key-lifecycle and data writes, and is Opus-gated. Nine routes stay in Python: they search, call an LLM or run the conversation pipeline.

Python source: `BasedHardware/omi` `origin/main` at `a09850cd62d`. Integration base: `08132ca50cd`. Routers are mounted by `backend/app_roles.py:265-270`. `developer_read` is included inside `developer` at `backend/routers/developer.py:1499-1501`, ahead of the `{conversation_id}` routes. The public contract is `docs/api-reference/openapi.json`. It lists 37 operations, which are the 42 routes below minus the four MCP key routes and the Firebase `POST /v1/conversations/from-segments`. Production flag values, traffic and Redis state were not read.

Go paths: `internal/api/developer` (unit), `internal/adapters/devapistore` (key store, grant document and developer reads), and `cmd/apid/auth_devapikey.go` (authenticator). This draft adds no code.

## Route inventory and slices

Auth: **K** = `AuthDevAPIKey` (`get_api_key_auth`, `backend/dependencies.py:275-314`). **F** = Firebase through `dependencies.get_current_user_id` (`backend/dependencies.py:65-88`). F is not the `endpoints.py` dependency that the Go `firebaseUser` ports; see [apix request](requests/apix-devapikey.md) item 5. Buckets are listed in charge order (`backend/utils/rate_limit_config.py:269-301`). Every K bucket is fail-closed (`backend/utils/other/endpoints.py:808-819`).

### Slice 1: reads (Codex Cloud pure-Go draft, then `m1` parity)

| # | Method and path | Python | Auth, scope | Buckets | Reads | Waits on |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | GET `/v1/dev/key` | `developer_key.py:15-41` | K, none | `dev:key_read` 120/h, keyed `app:developer_api:key:{key_id}` | `dev_api_keys/{key_id}` | apix item 3 |
| 2 | GET `/v1/dev/keys` | `api_key_management.py:94-104` | F | none | `dev_api_keys where user_id==uid` | apix item 5 |
| 3 | GET `/v1/mcp/keys` | `api_key_management.py:27-37` | F | none | `mcp_api_keys where user_id==uid` | apix item 5 |
| 4 | GET `/v1/mcp/keys/scopes` | `api_key_management.py:40-49` | F | none | none (static `connector_access("mcp_api_key")`) | apix item 5 |
| 5 | GET `/v1/dev/user/memories` | `developer.py:416-488` | K, `memories:read` | `dev:memories_read` 120/h | grant doc, `MemoryService.read` (`utils/memory/developer_memory_list.py:26`), encrypted page cache | gp-23 list authority |
| 6 | GET `/v1/dev/user/action-items` | `developer.py:880-935` | K, `action_items:read` | `dev:action_items_read` 120/h | `action_items_db.get_action_items` (`database/action_items.py:658`), developer page cache | gp-16 Reader |
| 7 | GET `/v1/dev/user/daily-summaries` | `developer.py:1268-1309` | K, `conversations:read` | `dev:conversation_reads_total` 60/h, then `dev:conversations_read` 60/h | `read_daily_summary_page` (`utils/daily_summary_validation.py:73`) | none |
| 8 | GET `/v1/dev/user/daily-summaries/{summary_id}` | `developer.py:1312-1355` | K, `conversations:read` | total, then `dev:conversation_detail_read` 60/h | not-found cache, one summary doc | none |
| 9 | GET `/v1/dev/user/folders` | `developer.py:1358-1380` | K, `conversations:read` | total, then `dev:conversations_read` | `folders_db.get_folders` (`database/folders.py:498`); never initializes system folders | gp-19 projection |
| 10 | GET `/v1/dev/user/conversations` | `developer.py:1504-1684` | K, `conversations:read` | total, then `dev:conversations_read`, plus `dev:conversation_transcript_read` 25/h when `include_transcript=true` | card page (`mcp_server/handlers/conversations.py:72`) or `get_conversations_without_photos`, speaker and folder names, page cache | gp-21 |
| 11 | GET `/v1/dev/user/conversations/{conversation_id}` | `developer.py:1765-1796` | K, `conversations:read` | total, then `dev:conversation_detail_read`, plus transcript bucket when asked | `read_conversation_item` (`utils/developer_item_reads.py:16`), not-found cache | gp-21 |
| 12 | GET `/v1/dev/user/goals` | `developer.py:2884-2906` | K, `goals:read` | `dev:goals_read` 120/h | `list_developer_goals` (`utils/goals_response.py:111`) | gp-25 |
| 13 | GET `/v1/dev/user/goals/{goal_id}` | `developer.py:2909-2939` | K, `goals:read` | `dev:goals_read` | point read with not-found cache, or a full `get_all_goals` scan when the cache is off (`database/goals.py:382,439`) | gp-25 |
| 14 | GET `/v1/dev/user/goals/{goal_id}/history` | `developer.py:3040-3058` | K, `goals:read` | `dev:goals_read` | `get_goal_history` (`database/goals.py:687`), at most 365 days | gp-25 |
| 15 | GET `/v1/dev/user/people` | `developer_read.py:144-149` | K, `people:read` (opt-in) | `dev:conversations_read` only, not the total | `mcp_server/handlers/other.py:134` | none |
| 16 | GET `/v1/dev/user/profile` | `developer_read.py:152-163` | K, `profile:read` (opt-in) | `dev:conversations_read` only | `users_db.get_ai_user_profile` (`mcp_server/handlers/profile.py:9`) | none |
| 17 | GET `/v1/dev/user/screen-activity` | `developer_read.py:166-208` | K, `screen_activity:read` (opt-in) | `dev:conversations_read` only | `screen_activity_core` (`mcp_server/handlers/other.py:340`), signed cursor `developer_screen_activity` | cursor key |

Order inside Slice 1: route 1 first, because it proves the authenticator with no content. Then routes 12-17 and 7-8, which need no other lane. Then 9, 6 and 5. Routes 10-11 come last.

### Slice 2: key lifecycle and developer writes (Opus-gated)

| # | Method and path | Python | Auth, scope | Buckets | Writes | Waits on |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | POST `/v1/dev/keys` (mint) | `api_key_management.py:107-145`, `database/dev_api_key.py:70-121` | F | see SCA-8351 | `dev_api_keys/{uuid4}`, then a merge on the grant doc; drops the in-process developer-status cache | apix item 5; a fenced batch (crash row) |
| 2 | DELETE `/v1/dev/keys/{key_id}` (revoke) | `api_key_management.py:148-162`, `database/dev_api_key.py:167-189` | F | none | Redis deny marker, cache purge, key delete, grant field delete | Redis port |
| 3 | POST `/v1/mcp/keys` | `api_key_management.py:52-75`, `database/mcp_api_key.py:201-259` | F | none | `mcp_api_keys/{uuid4}`, MCP grant seed, telemetry | apix item 5 |
| 4 | DELETE `/v1/mcp/keys/{key_id}` | `api_key_management.py:78-91`, `database/mcp_api_key.py:307-335` | F | none | MCP marker, cache purge, key delete, grant update | Redis port |
| 5 | DELETE `/v1/dev/user/memories/{memory_id}` | `developer.py:717-750` | K, `memories:write` | `dev:memories` 120/h | canonical delete | gp-23 apply authority |
| 6 | PATCH `/v1/dev/user/memories/{memory_id}` | `developer.py:753-809` | K, `memories:write` | `dev:memories` | content, visibility and product fields; visibility cleanup | gp-23 apply authority |
| 7 | POST `/v1/dev/user/action-items` | `developer.py:938-983` | K, `action_items:write` | `dev:action_items_write` 120/h | create, read back, FCM data message when due | gp-16 Writer |
| 8 | POST `/v1/dev/user/action-items/batch` | `developer.py:986-1043` | K, `action_items:write` | same | at most 50 creates, FCM per due item | gp-16 Writer |
| 9 | DELETE `/v1/dev/user/action-items/{action_item_id}` | `developer.py:1046-1069` | K, `action_items:write` | same | delete and reminder sync; 402 when locked | gp-16 Writer |
| 10 | PATCH `/v1/dev/user/action-items/{action_item_id}` | `developer.py:1072-1134` | K, `action_items:write` | same | update, read back, reminder sync | gp-16 Writer |
| 11 | DELETE `/v1/dev/user/conversations/{conversation_id}` | `developer.py:2700-2741` | K, `conversations:write` | `dev:conversations` 25/h | tombstone, frames, evidence, vector deletes | gp-22 erasure |
| 12 | PATCH `/v1/dev/user/conversations/{conversation_id}` | `developer.py:2744-2783` | K, `conversations:write` | same | title, discard or restore lifecycle | gp-22 lifecycle |
| 13 | POST `/v1/dev/user/goals` | `developer.py:2942-2979` | K, `goals:write` | `dev:goals_write` 120/h | legacy create, `goal_{12 hex}` id | gp-25 Store |
| 14 | PATCH `/v1/dev/user/goals/{goal_id}` | `developer.py:2982-3012` | K, `goals:write` | same | legacy update | gp-25 Store |
| 15 | PATCH `/v1/dev/user/goals/{goal_id}/progress` | `developer.py:3015-3037` | K, `goals:write` | same | legacy progress | gp-25 Store |
| 16 | DELETE `/v1/dev/user/goals/{goal_id}` | `developer.py:3061-3078` | K, `goals:write` | same | delete | gp-25 Store |

Python has no route that rotates a key or changes its scopes. Scopes are fixed when the key is minted, and rotation means mint plus revoke. Slice 2 must not add either.

### Subtract: stays in Python

| # | Method and path | Python | Why |
| --- | --- | --- | --- |
| 1 | GET `/v1/dev/user/memories/vector/search` | `developer.py:491-555` | vector search (`MemoryService.search`) |
| 2 | POST `/v1/dev/user/memories` | `developer.py:558-626` | LLM categorization when `category` is omitted (`utils/llm/memories.py:509`), canonical create, persona job |
| 3 | POST `/v1/dev/user/memories/batch` | `developer.py:629-714` | same, per item |
| 4 | POST `/v1/dev/user/ask` | `developer.py:1445-1496` | search plus `qa_rag` |
| 5 | POST `/v1/dev/user/conversations` | `developer.py:1687-1762` | `process_conversation` LLM pipeline |
| 6 | POST `/v1/conversations/from-segments` | `developer.py:2557-2625` | F route on the finalization pipeline; belongs to conversations-write and finalization, not this unit |
| 7 | POST `/v1/dev/user/conversations/from-segments` | `developer.py:2628-2697` | same pipeline |
| 8 | GET `/v1/dev/user/conversations/search` | `developer_read.py:77-116` | vector and keyword search |
| 9 | GET `/v1/dev/user/memories/search` | `developer_read.py:119-141` | search |

Totals: 17 Slice 1, 16 Slice 2 and 9 subtract, which is 42.

`from testing.parity_pack_v0.live_capture import capture_memory_write` (`developer.py:167`) is called only from subtracted routes 2 and 3 (`developer.py:609,692`). Go never ports it. Removing the import from production Python is a separate `main` change ([request](requests/integration.md) item 6).

## AuthDevAPIKey authenticator and scope contract

**Key format.** The raw key is `omi_dev_` plus `secrets.token_hex(16)`: 32 lowercase hex characters, 128 bits (`utils/dev_api_keys.py:6-15`). The stored hash is `sha256(secret_hex_without_prefix).hexdigest()` (`:18-22`), with no salt; 128 bits of key entropy make that sufficient. The display prefix is `omi_dev_{s[:4]}...{s[-4:]}`. The document is `dev_api_keys/{uuid4}` with `{id, user_id, name, hashed_key, key_prefix, created_at, last_used_at: null, app_id: "developer_api", scopes}` (`database/dev_api_key.py:85-97`). A name that contains a raw key is refused with 422 (`:76-77`).

**Header parse, in order** (`dependencies.py:281-299`, `utils/api_key_families.py:43-78`):

1. The header is absent or does not start with `Bearer ` (case-sensitive, one space): 401 `Missing or invalid Authorization header. Must be 'Bearer API_KEY'`. The token is `header[7:]`, not stripped.
2. The token starts `omi_mcp_`: 401 with the MCP-usage text and `This endpoint requires a Developer API key (Settings -> Developer -> Create Key).`
3. The token does not fullmatch `omi_dev_[0-9a-f]{32}`: 401 `Malformed Developer API key. Expected omi_dev_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix.` A Firebase token lands here.
4. No document matches: 401 `Unknown or revoked Developer API key. Check the full secret or create a new key.`

**Lookup and revocation fence** (`database/dev_api_key.py:221-336`, `database/api_key_cache.py`). The marker is `api_key:revoked:dev:{hash}`: permanent `"1"`, no TTL. A nil reply means not revoked, a non-empty reply means revoked, and anything else is unknown. The positive cache is `dev_api_key:{hash}`, holding JSON `{user_id, scopes, key_id, app_id, auth_context_version: 1}` for 3600 s. It is filled only by the Lua check-and-set (`api_key_cache.py:25-31,74-78`). The marker is read at entry, after a valid cache hit, after the Firestore query and after the durable update.

- An unknown marker at entry restarts the lookup with the positive cache disabled.
- A cache hit is honored only when the version is 1, `user_id` and `key_id` are valid, `app_id` is `developer_api` and the scopes need no repair.
- On a miss, the lookup queries `where hashed_key == h limit 1`, fills the cache through Lua, then updates `{id, last_used_at: now, app_id, scopes(normalized)}`. A `NotFound` from that update denies. **This update is part of the fence**, not bookkeeping ([apix request](requests/apix-devapikey.md) item 4).

**Scopes.** `normalize_api_key_scopes` (`database/api_key_metadata.py:159-173`) works as follows:

- A missing field stays `None`, and `has_scope(None, s)` means `s ∈ READ_ONLY_SCOPES`: conversations, memories, action items and goals read (`utils/scopes.py:34-52`).
- A list keeps only the known strings, deduplicated, in `AVAILABLE_SCOPES` order.
- Any other type becomes `[]`, which denies every scope.
- Mint stores `READ_ONLY_SCOPES` when `scopes` is omitted. An unknown scope is refused with 400 `Invalid scopes. Available: [...]`, which is Python list repr. `[]` is stored as `[]`.
- `GET /v1/dev/key` reports `READ_ONLY_SCOPES` for a `None` scopes field.

**Slice 1 test requirement: nil versus empty scopes.** The Go decoder must keep the two cases apart. A missing `scopes` field, a Firestore `null` and a cache JSON `null` decode to a `nil` slice, which means read-only. `[]` decodes to a non-nil empty slice, which denies every scope. Parity cases must cover a missing field, `null`, `[]`, a non-list value (which becomes `[]`), and a list with unknown and duplicate scopes (known ones kept, deduplicated, in `AVAILABLE_SCOPES` order), each read from both Firestore and the positive cache.

Memory routes map `memories:read` to `memories.read` and `memories:write` to `memories.write` (`dependencies.py:626-636`). They also require a live grant at `users/{uid}/memory_control/app_key_memory_grants` → `grants.developer_api.apps.developer_api.keys.{key_id}` (`utils/memory/product_authorization.py:234-265,405-431`).

**Principal.** `{Class: dev_api_key, Tenant: user_id, Scopes: normalized (nil = legacy read-only), RateKey: "dev:{uid}:developer_api:{key_id}"}`. `app_id` is always `developer_api`, so the per-key bucket is the effective subject.

**Admission order.** The Go order must reproduce Python's.

| Step | Python | Go |
| --- | --- | --- |
| 1. Key lookup, including the miss write | `dependencies.py:294-299` | authenticator plus `devapistore` lookup port |
| 2. Deletion gate (fail-closed 503; 403 `account_pending_deletion` or `account_deletion_in_progress`) | `dependencies.py:301`, `utils/other/endpoints.py:103-135` | `apigate`, `GateEnforced` |
| 3. G1 cutover, when enabled | `dependencies.py:302`, `:49-62` | `Fence` (apix item 1) |
| 4. G2 directory plane, when routing is not off | `dependencies.py:303-306`, `utils/other/endpoints.py:57-68` | `Fence` |
| 5. Ladder daily cap per uid, when `LADDER_V1_MCP_DAILY_CAPS_ENABLED`; it sets `X-Omi-Usage-*` headers | `dependencies.py:307,733-744`, `utils/ladder_v1.py:119-154` | `Fence` that adds headers, or recorded off |
| 6. Scope check (403 `Insufficient permissions. Required scope: X`) before any bucket | `dependencies.py:399-403` and peers | `Policy.Scope` (apix item 2) |
| 7. Buckets in table order, the transcript bucket inside the handler | `dependencies.py:406-419,463-467` | apix item 3 |

There is no BYOK fence (G3) on API-key routes. The four F routes run steps 1-4 with Firebase verification instead of step 1, and have no steps 5-7.

`apid` registration: add `auth[apix.AuthDevAPIKey] = devAPIKey{lookup: devapistore.New(...)}` in `cmd/apid/auth.go:authenticators`, with the type in `cmd/apid/auth_devapikey.go`. That file is shared and the captain owns it ([request](requests/integration.md) item 2).

## Reads, writes and cost

| Path | Firestore reads | Firestore writes | Redis | Other |
| --- | --- | --- | --- | --- |
| Auth, cache hit | 0 | 0 | 4 GET (entry marker, marker, cache, marker; `read_context` reads the marker again, `database/api_key_cache.py:87`) | none |
| Auth, cache miss | 1 query | 1 update | 3-4 GET and 1 Lua fill | none |
| Auth with Redis down | 1 query | 1 update | failed GETs | then 503 at the fail-closed limiter, after the write |
| Deletion gate | 0-1 (Redis first, Firestore authority) | 0 | 0-1 | none |
| Each bucket | 0 | 0 | 1 Lua | none |
| GET `/v1/dev/key` | 1 point | 0 | none | none |
| GET `/v1/dev/keys` | N keys | 0 | none | repairs are metrics only |
| Mint | 0 | key set plus grant merge (when memory scopes) | none | none |
| Revoke | 1 key and 1 grant | key delete and grant field delete | marker SET and DEL | none |
| Slice 1 data reads | as the owning lane's read, plus 1 grant doc for memories | 0 | page-cache GET and SET | no LLM |

The list caches are AES-GCM per uid and keyed by uid, key id and a credential hash (`utils/external_list_reads.py:217-270`). No token or id appears in a Redis key name. Compare `omi_api_request_seconds` and Firestore reads per route in the recorder before cutover. The recorder's Redis baseline for an auth cache hit is 4 GETs; Go must match it.

## Implicit state

- **Revocation marker** is permanent and is the only thing that stops a deleted key served from the positive cache. Go must read the same key with the same nil, non-empty and unknown semantics, and fill only through the same Lua script.
- **Positive cache** lives up to 3600 s. Its version field is `DEV_API_KEY_AUTH_CONTEXT_VERSION = 1` (`database/api_key_metadata.py:8`), and Go must write exactly that shape. Python and Go share these entries during the ramp.
- **`last_used_at`** advances only on a cache miss, so at most about once an hour per key. GET `/v1/dev/keys` shows it.
- **Memory grant document.** Mint merges it and revoke deletes the key's field. Developer auth never repairs it, unlike MCP auth (`database/mcp_api_key.py:111-156`).
- **Developer-status cache** is an in-process `TTLCache` of 300 s (`utils/dev_cache.py:17-38`), dropped on mint and revoke and read by the proactive-notification cap. A Go mint or revoke cannot drop Python's copy, so the exemption can be stale for at most 300 s ([request](requests/integration.md) item 5).
- **Not-found caches** `external-missing:v1:*` last 10 s for daily-summary and goal 404s (`utils/external_polling_cache.py:107-127`). Rate buckets live at `rl:{policy}:{key}` and are shared with Python while both serve.
- **Route precedence.** GET `/conversations/search` must reach Python before Go's GET `/{conversation_id}`. POST `/conversations/from-segments` must reach Python, not a Go 405 from the DELETE and PATCH pattern on the same path.

## Crash and race table

| State or interleaving | Exit |
| --- | --- |
| Revoke vs in-flight auth | The marker is set before the purge and before the delete. Auth re-reads the marker after every step, and an update `NotFound` denies. The window is one request that cleared its last checkpoint before the SET. Go keeps all four checkpoints. |
| Marker SET fails or is unconfirmed | 503 `API key revocation temporarily unavailable`; Firestore untouched; a retry is safe. |
| Marker set, then purge or delete crashes | The marker denies forever. The document and grant remain until a retry, which is idempotent. |
| Key deleted, grant removal crashes | An orphan grant remains under a dead uuid4 `key_id`. It is unreachable, because ids are never reused. |
| Mint times out after the key `set` | A retry mints a separate key. Go matches Python. |
| Mint crashes between the key `set` and the grant merge | The key works but memory routes refuse it with `missing_app_key_scope_grant`, and Python never repairs it. Go should write the key and grant in one fenced batch: same success output, one fewer failure state. That departure needs the captain's acceptance. |
| Mint vs account deletion | Python: a mint admitted before the marker and committed after `delete_account_credentials` lists keys (`services/users/account_deletion.py:112-117`) leaves a key, which the gate then blocks. Go fences the mint batch on the deletion marker. |
| Concurrent revokes of one key, or revoke of another user's or a missing key | 204 every time, nothing changes, and there is no ownership oracle. |
| Concurrent mints | The grant merge is a deep merge, so both key entries survive. |
| Cache fill vs revoke | The Lua script checks the marker and sets in one Redis operation, so a fill cannot revive a revoked key. |
| Redis unreachable | Auth falls to Firestore and still writes. The fail-closed limiter then answers 503. |
| Account erasure during a Slice 1 read | The gate checks once at admission. Handler reads go through the deletion-fenced read path (`apix.Call` as `docstore.Live`), as in sibling units. |
| Scope change after a cached auth | Cannot happen, because no route changes scopes. A future scope route would have to purge the cache the way revoke does. |

## Departures and integration

- Lookup cost parity: see SCA-8351.
- Proposed departure: commit the mint key and grant in one batch (crash table). Every other refusal string and order matches Python, and the recorder must confirm that.
- Requests: [apix](requests/apix-devapikey.md), [integration](requests/integration.md), [consumer ports](requests/consumer-ports.md).

ETA: Slice 1 routes 1-4 and 12-17, with the authenticator and parity cases, take 10-14 hours after apix items 1-4 land. Routes 5-11 add 8-12 hours once gp-16, gp-19, gp-21 and gp-23 expose their read ports. Slice 2 key lifecycle takes 6-8 hours plus Opus review. Slice 2 data writes follow their owning lanes' write ports.

SECURITY-FINDING: count=3 (redacted — see private tracker SCA-8351)
