# MCP REST, Slice 1

DESIGN: Port the two API-key-only MCP reads, `GET /v1/mcp/goals` and `GET /v1/mcp/action-items`, and the `AuthMCPKey` authenticator they need. Every other MCP surface stays Python in Wave 4.

Lane `gp-35-mcp`, unit `mcp`. Go packages `internal/api/mcprest` (routes, wire, ports, `rules/`) and `internal/adapters/mcpkeys` (authenticator and key touch). Python is read at `a09850cd62db`. Every cited Python file is byte-identical at Go base `08132ca50cdc` (`go-port/integration`). Status: design only. No code exists yet.

SECURITY-FINDING: count=5 (redacted — see private tracker SCA-8351)

## Routes

| Route | Python | Scope | Body | Data reads |
| --- | --- | --- | --- | --- |
| `GET /v1/mcp/goals` | `backend/routers/mcp.py:1114-1124`, `backend/utils/mcp_server/handlers/other.py:95-104`, `backend/database/goals.py:439-464,344-379,389-406` | `goals.read` | The bare list from `get_all_goals`. Each goal is the full stored document plus `normalize_goal_storage` overrides, newest `created_at` first. Docs with no `created_at` sort last. | One goal query: `is_active == true`, or every goal when `include_inactive=true`. |
| `GET /v1/mcp/action-items` (list) | `mcp.py:948-1000`, `backend/utils/mcp_server/handlers/action_items.py:31-72`, `backend/database/action_items.py:658-793` | `action_items.read` | `List[SimpleActionItem]` (`mcp.py:910-926`), offset cursor in `X-Next-Cursor` | Bucketed bounded list. Hard cap 2,000 (`database/action_items.py:372`). Fetches `limit+1` after `offset`. |
| `GET /v1/mcp/action-items?updated_since=` (sync) | `mcp.py:963-983`, `handlers/action_items.py:75-119`, `backend/database/action_item_sync.py:28-78` | `action_items.read` | Same rows plus `updated_at`, and `deleted: true` on soft tombstones. `(updated_at, id)` keyset cursor in `X-Next-Cursor`. | One query `updated_at >= since`, ordered `(updated_at, __name__)` ascending, `limit+1` (≤501), selecting `ACTION_ITEMS_LIST_SELECT_FIELDS` (`database/action_items.py:379-406`). |

Neither route runs `with_rate_limit`. Both take the `mcp:read` charge from `require_mcp_scope` (`backend/dependencies.py:181-203`). The contract doc is `backend/docs/mcp-rest-sync.md:1-80`.

### Query contract

| Param | Python | Go rule |
| --- | --- | --- |
| `include_inactive` | FastAPI `bool`, default false (`mcp.py:1116`) | FastAPI bool coercion. A bad value gives 422. |
| `limit` / `offset` | FastAPI `int`, default 100/0, then `limit = max(1, min(limit, 500))` and `offset = max(0, offset)` (`mcp.py:961-962`) | Same clamps after the 422 int check. |
| `completed`, `due_start_date`, `due_end_date` | FastAPI `bool`/`datetime` | Pydantic v2 coercion. Each parsed datetime's Python `isoformat()` goes into the cursor fingerprint (`handlers/action_items.py:43-47`). |
| `updated_since` | Present but blank: 400 `Invalid updated_since format: empty value. …`. Not ISO: 400 `… Expected ISO 8601.`. Naive: 400 `… explicit timezone offset.` (`backend/utils/mcp_memories.py:153-177`, `mcp.py:147-154`). | `datetime.fromisoformat` (3.11) after replacing every `Z` with `+00:00`. The same three 400 details. |
| `updated_since` + `completed`/`due_*` | 400 `completed/due-date filters are not supported with updated_since.` (`mcp.py:965-969`) | Same. |
| `updated_since` + `offset != 0` (after the clamp) | 400 `offset is not supported with updated_since; use cursor.` (`mcp.py:970-971`) | Same. |
| `cursor` + `offset != 0` (list) | 400 `cursor and offset are mutually exclusive.` (`backend/utils/mcp_server/cursors.py:184-185`) | Same. |

`incremental_sync_unsupported` (`mcp.py:157-167`) belongs to conversations and memories. It is not in Slice 1.

### Response projection (`internal/api/mcprest/rules`)

- **Action item.** `clean_action_item` (`backend/utils/mcp_data.py:51-69`) is projected through `SimpleActionItem`. The output has exactly `id, description, completed, created_at, due_at, completed_at, conversation_id, source, updated_at, deleted`, with null for missing fields. `due`, `reminder_origin` and `creation_receipt` are dropped by `response_model`.
  - If `is_locked` is set and the description is longer than 70 code points, it is cut to 70 code points plus `...`.
  - `source` follows `action_item_source` (`mcp_data.py:110-120`) over the selected fields only. `chat_session_id`, `message_id` and `manually_added` are never selected, so those branches cannot fire.
  - A row that fails `SimpleActionItem` validation is skipped (`mcp.py:929-945`).
  - List mode drops `deleted` rows (`handlers/action_items.py:63`).
- **Goal.** The full stored document goes through `normalize_goal_storage`. There is no field allowlist and no `GoalResponse` projection, which makes this shape different from `/v1/goals/all` (`backend/routers/goals.py:52-59`). A row whose `success_criteria` is not a list is skipped.
- **Encoding.** Datetimes are serialized the way FastAPI `jsonable_encoder` writes them. Parity cases pin this, not prose.

### Cursor codec (`rules`, pure)

The cursor is `base64url(json({"v":1,"k":kind,"u":uid,"p":position,"f":fp}))` with padding stripped. JSON uses compact separators, insertion order and ASCII escaping. `fp` is `sha256(json.dumps(filters, sort_keys=True, separators=(",",":"), default=str))[:16]` (`cursors.py:47-61`).

| Mode | `k` | filters | position |
| --- | --- | --- | --- |
| list | `rest_get_action_items` | `{"completed","due_start","due_end"}`, each an isoformat string or null | `{"offset": n}`: a JSON integer from 0 to 100000. Bool or float is refused. |
| sync | `rest_get_action_items` | `{"updated_since": since.isoformat()}` | `{"ts": rfc3339 with nanoseconds, "id": doc id}`. The id is non-blank and has no `/` (`cursors.py:98-146`). |

A token that is not a string, is empty, is longer than 4,096 characters, fails base64/JSON decoding, or does not match `v`/`k`/`u`/`f` answers 400 `Invalid cursor`. Go encodes byte-for-byte what Python encodes, so a cursor minted by one runtime resumes on the other during the ramp. The cursor is unsigned by design (`cursors.py:10-11`), and the store reads only the principal's tenant.

## `AuthMCPKey` contract (`internal/adapters/mcpkeys`)

### Admission order (Python `backend/dependencies.py:134-203`)

| Step | Python | Go owner |
| --- | --- | --- |
| 1 | Header shape, family, format (`dependencies.py:145-157`) | `mcpkeys` authenticator |
| 2 | Key lookup: revocation marker, positive cache, Firestore (`backend/database/mcp_api_key.py:348-516`) | `mcpkeys` authenticator, read-only |
| 3 | Account-deletion gate (`dependencies.py:165`) | apix shell, `GateEnforced` |
| 4 | G1 account cutover (`dependencies.py:166`, `backend/utils/other/endpoints.py:246-261`) | `Fence` from `gp-28`/`gp-33` |
| 5 | G2 directory plane (`dependencies.py:167-170`, `endpoints.py:57-68`) | `Fence` from `gp-33` |
| 6 | Ladder daily cap, while `LADDER_V1_MCP_DAILY_CAPS_ENABLED` is on (`dependencies.py:171,733-745`, `backend/utils/ladder_v1.py:119-154`) | Ramp gate L1, unported |
| 7 | Scope check: 403 (`dependencies.py:190-192`) | apix `Policy.Scopes` step ([request](requests/apix-scope-step.md)) |
| 8 | `mcp:read` limit, 300 per 3600 s (`dependencies.py:193-199`, `internal/platform/apix/testdata/python_vectors.json:1626-1629`) | apix shell, `SubjectAppKey`, `OutageRefuse` |
| 9 | Key touch on a cache miss (Python does it inside step 2, `mcp_api_key.py:457-496`) | `mcprest` handler through the `KeyUse` port, after admission |

The scope check runs after the gate and before the limiter. A deleting account therefore gets the gate's response, and a request without the scope spends no `mcp:read` slot. The touch moves after admission because apix authenticators write nothing (`internal/platform/apix/ports.go:7-9`).

### Key format and hash

- The header must start with `Bearer ` (case-sensitive, one space). The token is everything after the first 7 bytes (`dependencies.py:145-151`).
- A token starting with `omi_dev_` is the wrong family and gets 401 with the developer-key usage, `. `, the MCP expectation and `.` (`backend/utils/api_key_families.py:51-56`).
- Anything else that does not fully match `omi_mcp_[0-9a-f]{32}` is malformed and gets 401 (`api_key_families.py:59-65`). That includes Firebase tokens, uppercase hex and trailing bytes.
- The lookup hash is `sha256_hex(token[8:])`: the 32 hex secret, without the prefix (`mcp_api_key.py:358-361`, `backend/utils/mcp_api_keys.py:18-22`). The raw secret never leaves the authenticator.

### Lookup (read-only)

1. Read the marker `api_key:revoked:mcp:{hash}` (`backend/database/api_key_cache.py:38-51`).
   - A nonempty string or bytes means revoked: 401 unknown.
   - Nil means active.
   - Any other reply or a read error means unknown: skip the positive cache, and Firestore decides.
2. If the marker is active, read `mcp_api_key_auth:{hash}`.
   - The entry counts only if it is version 3 (`backend/database/api_key_metadata.py:7`) and passes `_valid_cached_auth_context` (`mcp_api_key.py:182-198`): `user_id` is valid, `key_id` is a nonempty string, `app_id` matches `[A-Za-z0-9][A-Za-z0-9_-]{0,127}` with no raw-key text, and its scopes normalize nonempty and need no repair.
   - On a valid hit, read the marker again. Revoked gives 401. Active returns the principal. Unknown falls through to Firestore.
   - A legacy `mcp_api_key:{hash}` entry or a malformed entry counts as a miss.
3. On a miss, query `mcp_api_keys where hashed_key == hash limit 1`. Python bounds this read at 5 s (`backend/database/mcp_auth_read.py:20,61-63`); Go uses the same budget.
   - No document gives 401 unknown.
   - Read the marker again. Revoked gives 401.
   - Refuse with 401 if `user_id` is not a trimmed nonempty string free of raw-key text (`api_key_metadata.py:209-216`), or if `app_id` is present but invalid (`mcp_api_key.py:438-446`).
   - A missing `app_id` becomes `mcp-api`. That counts as a repair.
4. Return `Principal{Class: AuthMCPKey, Tenant: uid, Scopes: normalized, RateKey: "mcp:"+uid+":"+app_id+":"+key_id}`. That is the same subject as `check_api_key_rate_limit` (`endpoints.py:808-819`): counter `rl:mcp:read:mcp:{uid}:{app}:{key}`.
   - Also return `Key{ID, App, Fresh}`. `Fresh` is true only on the Firestore path.
   - `key_id` and `app_id` are always nonempty here, so Python's `unknown_app` and `Missing API key identity` branches cannot occur for MCP keys.

### Scope normalization (`backend/utils/mcp_scopes.py:26-44`, `backend/config/mcp_scopes.py:10-29`)

| Stored key | Effective scopes |
| --- | --- |
| `explicit_scopes: true`, list of supported scopes | That list, filtered to supported scopes, sorted, duplicates removed |
| `explicit_scopes: true`, scopes missing, empty, non-list or all unsupported | `[]`. Authentication succeeds on the Firestore path, and every route then answers 403. A cached entry with `[]` is invalid (`mcp_api_key.py:191`), so the request goes to Firestore. |
| Not explicit: scopes missing, `null`, `[]`, non-list, or any list | The 10 default scopes plus any requested `people.cleanup`, sorted. Both Slice 1 scopes are included. |
| Cache hit | Normalized as explicit (`mcp_api_key.py:183,402`) |

`has_scope(None, …)` (`backend/utils/scopes.py:47-52`) cannot be reached here, because MCP lookups always return a list.

### Refusals

| Status | Detail | Reason | When |
| --- | --- | --- | --- |
| 401 | `Missing or invalid Authorization header. Must be 'Bearer API_KEY'` | `unauthenticated` | Step 1 |
| 401 | Wrong-family text (see above) | `unauthenticated` | `omi_dev_` token |
| 401 | `Malformed MCP API key. Expected omi_mcp_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix.` | `unauthenticated` | Shape check |
| 401 | `unknown_api_key_detail("mcp")` (`api_key_families.py:68-77`) | `unauthenticated` | Revoked, absent, bad uid or app, or touch found the key deleted |
| 503 | `{"code":"auth_unavailable","retryable":true}`, `Retry-After: 1` | `auth_unavailable` | Firestore lookup failed or timed out (departure D1) |
| 403 / 503 | Shell gate responses (`internal/platform/apix/rules/respond.go:57-64`) | `account_deleting` / `gate_unavailable` | Step 3 |
| per fence | The fence owner's response | per fence | Steps 4–5 |
| 403 | `Insufficient permissions. Required scope: goals.read` or `…: action_items.read` | `forbidden` | Step 7 |
| 429 | `Rate limit exceeded. Try again in Ns.` with `Retry-After`, `X-RateLimit-Limit` and `X-RateLimit-Remaining: 0` (`respond.go:70-77`) | `rate_limited` | Step 8 |
| 503 | `Rate limiter unavailable` | `limiter_unavailable` | Limiter down (fail closed) |
| 422 | FastAPI query issues | shell | Decode |
| 400 | The query and cursor details above | `mcp_bad_request` | Handler |
| 503 | `Action items aren't queryable right now because a search index is still being built. Retry in a few minutes.`, `Retry-After: 60` (`backend/utils/mcp_server/errors.py:100-105`, `mcp.py:170-187`) | `mcp_index_building` | Store reports a missing index |

## Ports (`internal/api/mcprest/ports.go`)

The unit imports only `apix`, `clock` and its own `rules`. Store rows cross the boundary as `map[string]any` (`Document`). `cmd/apid/mount_mcprest.go` adapts `goalstore` and `actionitemstore` to these ports. No unit imports another, and no adapter imports another.

```go
type Document = map[string]any

// Goals is implemented over goalstore by the binary (request goals-stored-list).
type Goals interface {
    // StoredList returns normalize_goal_storage rows, newest created_at first, all fields,
    // inside one fenced snapshot.
    StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]Document, error)
}

// ActionItems is implemented over actionitemstore by the binary (request action-items-sync-page).
type ActionItems interface {
    // List is the store's product-ordered list: Limit = page+1, Offset as given, no budget.
    List(ctx context.Context, call apix.Call, q ListQuery) ([]Document, error)
    // SyncPage is database/action_item_sync.py:28-78. resume is the last emitted row's raw
    // (updated_at, id), present only when a lookahead row exists.
    SyncPage(ctx context.Context, call apix.Call, since time.Time, after *Keyset, limit int) (rows []Document, resume *Keyset, err error)
}

// KeyUse is implemented by internal/adapters/mcpkeys.
type KeyUse interface {
    // Touch runs only when Principal.Key.Fresh is set.
    Touch(ctx context.Context, call apix.Call) error
}

var (
    ErrIndexBuilding = errors.New("mcp: action-item index is building") // 503 above
    ErrKeyRevoked    = errors.New("mcp: key revoked during touch")       // 401 unknown key
)
```

`ListQuery{Completed *bool; DueStart, DueEnd *time.Time; Limit, Offset int}` and `Keyset{At time.Time; ID string}` are plain unit types. A store error that is not one of the two sentinels reaches the shell unchanged. The shell turns `docstore.ErrOwnerDeleting` into its gate response and anything else into 500.

### `KeyUse.Touch`

This replaces the batch at `mcp_api_key.py:457-504`. Steps in order:

1. Run a fenced read of `users/{uid}/memory_control/app_key_memory_grants` and evaluate `_ensure_mcp_memory_grant`'s "is current" rule (`mcp_api_key.py:111-146`).
2. If any repair is needed (document `id` differs from the doc id, `app_id` missing, scopes need repair, or the grant is not current), or `last_used_at` is null, write nothing. Python repairs the key the next time it authenticates it (D2).
3. Otherwise, in one global transaction, read `mcp_api_keys/{key_id}`. If the document is gone, return `ErrKeyRevoked`. If not, update `{id, last_used_at: now, app_id, scopes, explicit_scopes?}`. The new values equal the stored ones except `last_used_at`.
4. Fill both positive-cache keys with Python's `_FILL_IF_ACTIVE` Lua, TTL 3600, using the version-3 payload including `agent` (`backend/database/redis_db.py:840-871`, `api_key_cache.py:25-31,74-78`).
5. Read the marker. Revoked returns `ErrKeyRevoked`. A failed fill is not an error.

## Reads, writes and cost

Costs are per request. "Marker" means the apix gate's deletion-marker read.

| Path | Firestore reads | Firestore writes | Redis |
| --- | --- | --- | --- |
| Auth, cache hit | 0 | 0 | 3 GETs: marker, entry, marker. Python does 4 (`api_key_cache.py:81-92` re-reads the marker). |
| Auth, miss | 1 query (min 1 billed) | 0 | Marker GETs ≤ 3 plus entry and legacy GETs |
| Touch (miss, nothing to repair) | 2: grant doc and key doc | 1: key doc. At most once per key per cache TTL. | 1 EVAL and 1 GET |
| Touch (repair needed or never used) | 1: grant doc | 0 | 0 |
| Gate | 1 marker | 0 | 0 |
| Limiter | 0 | 0 | 1 counter |
| Goals | Goal count (min 1) plus 1 fence marker | 0 | 0 |
| Action-items list | ≤ 2,000 plus deleted slack, plus 1 fence marker. Same reader as `GET /v1/action-items` without a budget. | 0 | 0 |
| Action-items sync | ≤ `limit+1` (≤ 501) plus 1 fence marker | 0 | 0 |

No route calls an LLM, the vector index or an external API. Go adds one Firestore read over Python per data route (the store's in-snapshot fence) and saves one Redis GET per cache hit.

## Implicit state

- **Revocation marker** `api_key:revoked:mcp:{hash}`. It has no TTL and is written before the cache purge and before the key document is deleted (`backend/database/redis_db.py:892-896`, `mcp_api_key.py:307-335`). It is the only thing that revokes a key immediately.
- **Positive cache** `mcp_api_key_auth:{hash}` holds JSON v3 with a 3,600 s TTL. A legacy entry `mcp_api_key:{hash}` holds only the uid. Go fills both or neither.
- **Key document fields.** `explicit_scopes` decides normalization. A missing `app_id` means `mcp-api`. `last_used_at` null means the key was never used: it drives the first-use telemetry claim `mcp:key:first_use:{key_id}` (7 days, `redis_db.py:825-836`) and the app's "last used" display.
- **Shared `mcp:read` counter.** Go and Python share it, 300 per hour per key. Every MCP REST read and write that still runs on Python spends the same counter.
- **Cursors.** Kind is `rest_get_action_items`. A cursor carries no expiry. The filter fingerprint is computed over Python's `isoformat` strings.
- **Sync feed.** Rows without `updated_at` are outside the feed. Hard deletes leave no row.
- **Goal documents.** Arbitrary stored fields pass through to the client.
- **Flags.** Python reads the ladder flag `LADDER_V1_MCP_DAILY_CAPS_ENABLED` (`backend/config/ladder_v1.py:30-33`), `DIRECTORY_ROUTING_MODE` (`backend/config/directory_routing.py:16-22`) and the cutover enforcement switch on every request. Go reads none of them. While any of them is on in production, the matching gate blocks the ramp.

## Crash and race table

| State or interleaving | Go behavior |
| --- | --- |
| Key revoked before or while the authenticator runs | The marker is checked on entry, after a cache hit, after the Firestore read, and after the touch. Any revoked read gives 401. |
| Key revoked after the last marker check | That one request finishes its reads. The window is one request, bounded by the `default_method` timeout. The next request gets 401. |
| Revoke deletes the key doc during the touch | The global transaction reads the doc first and finds it gone: 401 and no write. Python's batch NotFound gives the same result (`mcp_api_key.py:481-484`). |
| Fill racing a revoke | The Lua fill writes nothing once the marker exists, and Redis orders it after the marker SET. |
| Marker unreadable (Redis down) | No cache read and no fill. Firestore decides. If Firestore is also down, 503 `auth_unavailable`. |
| Malformed or legacy cache entry | Counted as a miss. Python's cache ERROR mode does not fill, and neither does Go. |
| Crash after the touch commits, before the fill | The next request misses and touches again. All values are the same. |
| Cursor tampered with: bad base64, wrong `k`/`u`/`f`, bad position | 400 `Invalid cursor`. A forged position still reads only the caller's own tenant. |
| Cursor reused after an hour, a day or later | It has no expiry. Offset cursors can skip or repeat rows when the list changed, matching Python. Keyset cursors resume exactly after `(updated_at, id)`. A row updated since then is emitted again later. |
| Cursor minted by Python and used on Go, or the reverse | Byte-identical codec. A parity case checks both directions. |
| Account deletion starts mid-sync | The next page gets the gate's 403. A page already admitted reads inside `FencedRead`, which reads the marker in its snapshot and returns the shell's deleting response, not rows. |
| Account deletion during the touch | Go writes no tenant document. The key update is global, and deletion removes the key (`backend/services/users/account_deletion.py:116`), so the existence check refuses it. |
| Concurrent writes during a goals or list scan | One read-only snapshot per request. Python streams outside a transaction (D3). |
| Limiter unreachable | 503, fail closed. Python does the same (`endpoints.py:819`). |
| Process dies mid-response | Nothing durable was written on the data path. |

## Departures

- **D1** A key lookup that fails or times out answers 503 `auth_unavailable` with `Retry-After: 1`. Python lets the exception become 500.
- **D2** The touch runs after admission and only for keys that need no repair and have been used before. Refused requests do not update `last_used_at`. Legacy-key repair and first-use telemetry stay with Python until the [product-event request](requests/key-first-use-event.md) lands. A key used only on Go routes keeps its stored `last_used_at`, so the ramp waits on that request.
- **D3** Goal and action-item reads take one fenced snapshot.
- **D4** A cache hit reads the marker twice, not three times.

## Subtract

### Python dead code (separate cleanup PR on `main`, not in this lane)

| Symbol | Where | Evidence at `a09850cd62db` |
| --- | --- | --- |
| `get_uid_from_mcp_api_key` | `backend/dependencies.py:94-131` | No route depends on it. It is named only in a comment (`backend/utils/mcp_server/transport.py:538`), a docstring (`dependencies.py:141`), epics docs and tests. |
| `get_user_id_by_api_key` | `backend/database/mcp_api_key.py:338-345` | No caller outside tests and docs. |
| `get_user_and_scopes_by_api_key` (MCP) | `backend/database/mcp_api_key.py:519-520` | Its only caller is the dead function above. The dev-key function of the same name is live. |
| `get_cached_mcp_api_key_user_id`, `get_cached_mcp_api_key_auth_context` | `backend/database/redis_db.py:874-878,886-889` | They call only each other. No caller outside tests. |
| `MCP_FULL_ACCESS_SCOPES` re-export | `backend/database/mcp_api_key.py:36` | Only `tests/unit/test_api_key_listability_contract.py` imports it from this module. |

### Wave-4 non-goals (stay Python)

- **Hosted JSON-RPC transport.** `GET`, `POST` and `DELETE` on `/v1/mcp`, `/v1/mcp/` and `/v1/mcp/sse` (`backend/routers/mcp_sse.py:107-148`), plus `GET /v1/mcp/sse/info` (`:250`).
- **OAuth server and `AuthMCPOAuth`.** `/.well-known/oauth-protected-resource*`, `/.well-known/oauth-authorization-server` and `/.well-known/openai-apps-challenge` (`mcp_sse.py:158-188`). `GET`/`POST /authorize` and `POST /token` (`:193-244`). `GET /v1/mcp/oauth/grants` and `DELETE /v1/mcp/oauth/grants/{grant_id}` (`mcp.py:235-243`).
- **Profile.** `GET /v1/mcp/profile` (`mcp.py:363`, helper `:339`).
- **Slice 2 and later reads.** Memories (`mcp.py:399,418`), conversations (`:576,777,804,853`), chat (`:1140`), people (`:1186`), screen activity (`:1253`) and daily summaries (`:1301`).
- **Every write, search and LLM tool.** Memories POST, DELETE and PATCH (`:258,293,310`). Action-item search, create, complete, update and delete (`:1045-1099`). People rename and dismiss (`:1212,1233`). All of `backend/utils/mcp_server/`.
- **Key management** under `/v1/mcp/keys*` (`backend/routers/api_key_management.py`).

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [apid-registration](requests/apid-registration.md) | `gp-00-captain` | Mount and `AuthMCPKey` registration |
| [fence-gates](requests/fence-gates.md) | `gp-28`, `gp-33`, `gp-27`, captain | Ramp (G1, G2, L1) |
| [apix-scope-step](requests/apix-scope-step.md) | `gp-01-apix` | Mount |
| [docstore-mcp-keys](requests/docstore-mcp-keys.md) | `gp-00-captain` | Authenticator and touch |
| [goals-stored-list](requests/goals-stored-list.md) | `gp-25-goals` | `GET /v1/mcp/goals` |
| [action-items-sync-page](requests/action-items-sync-page.md) | `gp-16-actionitems` | `GET /v1/mcp/action-items` |
| [route-policy-manifest](requests/route-policy-manifest.md) | Python owner (separate `main` PR) | `CheckPolicies` |
| [key-first-use-event](requests/key-first-use-event.md) | `gp-14-telemetry`, captain | Ramp (D2) |
