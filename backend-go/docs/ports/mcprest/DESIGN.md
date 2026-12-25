# MCP REST, Slice 1

## Direct-to-main staging after #28170

Reviewed against Python at `c3ea45e9fc`. Both GET routes declare `EffectMutation` because admission can update `last_used_at`. The action-item list and sync modes share a single route. Sync reads persisted watermarks and writes no progress. Neither route is mounted. The [current handoff](requests/slice-1-staging.md) supersedes the original integration requests below.

**Rev 2 (2026-12-11), review follow-up.** Changes from rev 1:

- **B1:** `AuthMCPKey` always returns non-nil scopes, and an explicit-empty key returns `[]string{}`. A nil `Principal.Scopes` means `READ_ONLY_SCOPES` only for `AuthDevAPIKey`. `AuthFirebaseUser` is exempt. Any other scoped class with nil scopes is denied.
- **B2:** The list-cursor filter `completed` is a JSON boolean or null. The canonical fingerprint bytes are pinned as bidirectional parity vectors.
- **B3:** `Touch` runs before any store read, and any touch error ends the request. `KeyRef.Fill` carries Python's `cache_available`. Every `Fresh` touch reads the key document.
- **New departures:** D5 (unknown revocation marker) and D6 (integers that do not fit in 64 bits).
- **Citations:** refreshed to `origin/main` `eac3c43b5b1d`.
- **N2–N8:** The cache payload carries `memory_grant_seeded` and `agent`. Goal listing filter and sort are exact. Sync resume uses the stored row. Byte-identity is scoped to encoding. The `Fence` slot is requested for `AuthMCPKey`. `Touch` writes only `last_used_at`.

DESIGN: Port the two API-key-only MCP reads, `GET /v1/mcp/goals` and `GET /v1/mcp/action-items`, and the `AuthMCPKey` authenticator they need. Every other MCP surface stays Python in Wave 4.

Lane `gp-35-mcp`, unit `mcp`. Go packages: `internal/api/mcprest` (routes, wire, ports, `rules/`) and `internal/adapters/mcpkeys` (authenticator and key touch). Python is read at `origin/main` `eac3c43b5b1d`. Every cited Python file is byte-identical at Go base `08132ca50cdc` (`go-port/integration`), with two exceptions:

- `backend/database/mcp_api_key.py` gained a memory-grant delete fix at `:171-184`, outside the auth path. Every later line moved down by 7. Citations here use the `eac3c43b5b1d` numbering.
- `backend/route_policy_manifest.yaml` gained one unrelated route.

Slice 1 is staged. The [handoff](requests/slice-1-staging.md) tracks the remaining wiring and rollout gates. The parity review used Python at `9c0b5cd8a669` and Go integration at `4eea163ae93f`. The original revision references below describe the design baseline.

SECURITY-FINDING: count=7 (redacted — see private tracker SCA-8351)

## Routes

| Route | Python | Scope | Body | Data reads |
| --- | --- | --- | --- | --- |
| `GET /v1/mcp/goals` | `backend/routers/mcp.py:1114-1124`, `backend/utils/mcp_server/handlers/other.py:95-104`, `backend/database/goals.py:439-464,344-379,389-406` | `goals.read` | The bare list from `get_all_goals`. Each goal is the full stored document plus the `normalize_goal_storage` overrides, newest `created_at` first. Docs with no `created_at` sort last. | One goal query: `is_active == true`, or every goal when `include_inactive=true`. |
| `GET /v1/mcp/action-items` (list) | `mcp.py:948-1000`, `backend/utils/mcp_server/handlers/action_items.py:31-72`, `backend/database/action_items.py:658-793` | `action_items.read` | `List[SimpleActionItem]` (`mcp.py:910-926`), with an offset cursor in `X-Next-Cursor`. | A bucketed, bounded list with a hard cap of 2,000 (`database/action_items.py:372`). It fetches `limit+1` after `offset`. |
| `GET /v1/mcp/action-items?updated_since=` (sync) | `mcp.py:963-983`, `handlers/action_items.py:75-119`, `backend/database/action_item_sync.py:28-78` | `action_items.read` | The same rows plus `updated_at`, and `deleted: true` on soft tombstones. An `(updated_at, id)` keyset cursor goes in `X-Next-Cursor`. | One query, `updated_at >= since`, ordered `(updated_at, __name__)` ascending, `limit+1` (at most 501), selecting `ACTION_ITEMS_LIST_SELECT_FIELDS` (`database/action_items.py:379-406`). |

Neither route runs `with_rate_limit`. Both take the `mcp:read` charge from `require_mcp_scope` (`backend/dependencies.py:181-203`). The contract doc is `backend/docs/mcp-rest-sync.md:1-80`.

### Query contract

| Param | Python | Go rule |
| --- | --- | --- |
| `include_inactive` | FastAPI `bool`, default false (`mcp.py:1116`) | FastAPI bool coercion. A bad value gives 422. |
| `limit` / `offset` | FastAPI `int`, default 100/0. Then `limit = max(1, min(limit, 500))` and `offset = max(0, offset)` (`mcp.py:961-962`). Python ints have no size limit, so `limit=10**30` clamps to 500. | The same clamps after the 422 int check. A value that does not fit in a signed 64-bit integer gives 422 (D6). |
| `completed` | FastAPI `Optional[bool]` | Pydantic v2 bool coercion. It goes into the cursor fingerprint as the JSON boolean `true`/`false`, or `null` when absent (`handlers/action_items.py:43-47`). |
| `due_start_date`, `due_end_date` | FastAPI `Optional[datetime]` | Pydantic v2 datetime coercion. Each parsed value's Python `isoformat()` string, or `null`, goes into the fingerprint (`handlers/action_items.py:45-46`). |
| `updated_since` | Present but blank: 400 `Invalid updated_since format: empty value. …`. Not ISO: 400 `… Expected ISO 8601.`. Naive: 400 `… explicit timezone offset.` (`backend/utils/mcp_memories.py:153-177`, `mcp.py:147-154`). | `datetime.fromisoformat` (3.11) after replacing every `Z` with `+00:00`. The same three 400 details. |
| `updated_since` + `completed`/`due_*` | 400 `completed/due-date filters are not supported with updated_since.` (`mcp.py:965-969`) | Same. |
| `updated_since` + `offset != 0` (after the clamp) | 400 `offset is not supported with updated_since; use cursor.` (`mcp.py:970-971`) | Same. |
| `cursor` + `offset != 0` (list) | 400 `cursor and offset are mutually exclusive.` (`backend/utils/mcp_server/cursors.py:184-185`) | Same. |

`incremental_sync_unsupported` (`mcp.py:157-167`) belongs to conversations and memories. It is not in Slice 1.

### Response projection (`internal/api/mcprest/rules`)

- **Action item.** `clean_action_item` (`backend/utils/mcp_data.py:51-69`) is projected through `SimpleActionItem`. The output has exactly `id, description, completed, created_at, due_at, completed_at, conversation_id, source, updated_at, deleted`, with null for missing fields. `due`, `reminder_origin` and `creation_receipt` are dropped by `response_model`.
  - `database/action_item_codec.py:87` prepares stored rows first. Missing or null completion derives from status. Missing source defaults to `legacy`, while explicit null allows the conversation fallback. Nonempty ISO strings are normalized to UTC and malformed ones are dropped before response validation.
  - If `is_locked` is set and the description is longer than 70 code points, it is cut to 70 code points plus `...`.
  - `source` follows `action_item_source` (`mcp_data.py:110-120`) over the selected fields only. `chat_session_id`, `message_id` and `manually_added` are never selected, so those branches cannot fire.
  - A row that fails `SimpleActionItem` validation is skipped (`mcp.py:929-945`). The skip happens after the cursor is computed (see the cursor codec), so a skipped row never moves the cursor.
  - List mode drops `deleted` rows before it pages (`handlers/action_items.py:63`).
- **Goal.** `GET /v1/mcp/goals` returns the full stored document through `normalize_goal_storage`. It has no field allowlist and no `GoalResponse` projection, so its shape differs from `/v1/goals/all` (`backend/routers/goals.py:52-59`). The list is built in this order:
  1. **Per-row skip.** Each streamed row is normalized on its own. If `normalize_goal_storage` raises `AttributeError`, `TypeError` or `ValueError`, the row is skipped (`goals.py:399-405`). That includes failures inside metric parsing (`_metric_from_storage`, `goals.py:352`), not only a non-list `success_criteria` (`:356-357`). Go's `normalized` must report a skip for exactly the inputs where Python raises one of those three classes. A store read error still fails the request.
  2. **Second active filter.** When `include_inactive` is false, rows whose normalized `is_active` is false are dropped after normalization (`goals.py:461-462`). Normalization recomputes `is_active` from `status` (`:375`), so a row stored with `is_active == true` but status `achieved` or `abandoned` is dropped.
  3. **Sort.** The key is the coerced `created_at`, with missing values as `datetime.min` (`goals.py:258-259`). Python sorts with `sort(..., reverse=True)` (`:463`), which is stable: rows with equal keys keep stream order. Go uses `sort.SliceStable` with a strict "later than" comparator. Go must never sort ascending and then reverse, because that would invert ties.
- **Encoding.** Both routes use FastAPI response models. Pydantic writes UTC timestamps with `Z` and six fractional digits when microseconds are nonzero. Cursor fingerprints still use Python `isoformat()`.

### Cursor codec (`rules`, pure)

The cursor is `base64url(json({"v":1,"k":kind,"u":uid,"p":position,"f":fp}))` with the padding stripped. The JSON uses compact separators, insertion order and ASCII escaping. `fp` is `sha256(json.dumps(filters, sort_keys=True, separators=(",",":"), default=str))[:16]`, with the hex digest cut to 16 characters (`cursors.py:47-61`).

| Mode | `k` | filters | position |
| --- | --- | --- | --- |
| list | `rest_get_action_items` | `{"completed": true \| false \| null, "due_start": isoformat \| null, "due_end": isoformat \| null}`. `completed` is a JSON boolean, never a string (`handlers/action_items.py:43-47`). | `{"offset": n}`, a JSON integer from 0 to 100000. A bool or float is refused. `n` is `offset + consumed`, counted over the non-deleted rows the store returned, before the `SimpleActionItem` skip. |
| sync | `rest_get_action_items` | `{"updated_since": since.isoformat()}` | `{"ts": RFC 3339 with nanoseconds, "id": doc id}`. The id is non-blank and has no `/` (`cursors.py:98-146`). The position is the last **stored** row of the page, the `resume` the store returns (`handlers/action_items.py:94-118`). It is computed before `_validate_simple_action_items` drops malformed rows. |

**Pinned fingerprint vectors (required parity cases).** These are the canonical bytes `json.dumps` produces at `eac3c43b5b1d`. Go hashes exactly these bytes.

| Filters | Canonical JSON bytes | `fp` |
| --- | --- | --- |
| `completed=true`, `due_start_date=2026-01-01T00:00:00Z` | `{"completed":true,"due_end":null,"due_start":"2026-01-01T00:00:00+00:00"}` | `5fee4c4604418afb` |
| none | `{"completed":null,"due_end":null,"due_start":null}` | `787e45f3b5a4c06f` |
| `completed=false`, `due_end_date=2026-03-31T23:59:59.5-07:00` | `{"completed":false,"due_end":"2026-03-31T23:59:59.500000-07:00","due_start":null}` | `e621922232fa7d19` |

**Pinned full-cursor vector.** The inputs are uid `uid-1`, list mode, offset 100, and the first filter row above. The payload bytes are `{"v":1,"k":"rest_get_action_items","u":"uid-1","p":{"offset":100},"f":"5fee4c4604418afb"}`. The token is `eyJ2IjoxLCJrIjoicmVzdF9nZXRfYWN0aW9uX2l0ZW1zIiwidSI6InVpZC0xIiwicCI6eyJvZmZzZXQiOjEwMH0sImYiOiI1ZmVlNGM0NjA0NDE4YWZiIn0`. The parity case runs both directions:

- A Python-minted token resumes at offset 100 on Go.
- Go mints the same token string for the same inputs, and Python accepts it.

Firestore `DatetimeWithNanoseconds.rfc3339()` emits `.000000Z` for a whole second and strips trailing fractional zeros for nonzero nanoseconds. Use the unmodified timestamp for sync resume.

Go's `isoformat` must match Python's exactly. That means `+00:00` for UTC, microseconds only when they are nonzero (6 digits), no offset for a naive value, and `±HH:MM[:SS]` offsets.

A token answers 400 `Invalid cursor` if it is not a string, is empty, is longer than 4,096 characters, fails base64 or JSON decoding, or does not match `v`/`k`/`u`/`f`. The cursor is unsigned by design (`cursors.py:10-11`), and the store reads only the principal's tenant.

**Byte-identity covers the encode side only.** Go's encoder emits exactly the bytes Python's encoder emits, so a cursor minted by either runtime resumes on the other during the ramp. Python's decoder is more lenient than Go's in two ways. Its base64 decode is non-strict. Its `payload.get("v") != 1` check also accepts `true` and `1.0`. Go decodes strictly. Only a hand-forged token can show the difference, and such a token still reads only the caller's own tenant. This is not a departure.

## `AuthMCPKey` contract (`internal/adapters/mcpkeys`)

### Admission order (Python `backend/dependencies.py:134-203`)

| Step | Python | Go owner |
| --- | --- | --- |
| 1 | Header shape, family, format (`dependencies.py:145-157`) | `mcpkeys` authenticator |
| 2 | Key lookup: revocation marker, positive cache, Firestore (`backend/database/mcp_api_key.py:355-523`) | `mcpkeys` authenticator, read-only |
| 3 | Account-deletion gate (`dependencies.py:165`) | apix shell, `GateEnforced` |
| 4 | G1 account cutover (`dependencies.py:166`, `backend/utils/other/endpoints.py:246-261`) | The shell's `Fence` slot ([request](requests/apix-scope-step.md)), adapter from `gp-28`/`gp-33`. It must run for `AuthMCPKey`, not only `AuthFirebaseUser`. |
| 5 | G2 directory plane (`dependencies.py:167-170`, `endpoints.py:57-68`) | The same `Fence` slot, adapter from `gp-33` |
| 6 | Ladder daily cap, while `LADDER_V1_MCP_DAILY_CAPS_ENABLED` is on (`dependencies.py:171,733-745`, `backend/utils/ladder_v1.py:119-154`) | Ramp gate L1, unported |
| 7 | Scope check, 403 (`dependencies.py:190-192`) | apix `Policy.Scopes` step ([request](requests/apix-scope-step.md)) |
| 8 | `mcp:read` limit, 300 per 3600 s (`dependencies.py:193-199`, `internal/platform/apix/testdata/python_vectors.json:1626-1629`) | apix shell, `SubjectAppKey`, `OutageRefuse` |
| 9 | Key touch on a cache miss. Python does it inside step 2 (`mcp_api_key.py:464-511`). | The `mcprest` handler, through the `KeyUse` port. It runs after admission and **before any store read**. |

The custom route declaration uses `mcp:scoped_read` so it can mount alongside the OAuth app-key policy. Both paths charge the same `mcp:read` counter. The scope check runs after the gate and before the limiter. A deleting account therefore gets the gate's response, and a request without the scope spends no `mcp:read` slot. The touch moves after admission because apix authenticators write nothing (`internal/platform/apix/ports.go:7-9`).

### Key format and hash

- The header must start with `Bearer ` (case-sensitive, one space). The token is everything after the first 7 bytes (`dependencies.py:145-151`).
- A token that starts with `omi_dev_` is the wrong family. It gets 401 with the developer-key usage, `. `, the MCP expectation and `.` (`backend/utils/api_key_families.py:51-56`).
- Anything else that does not fully match `omi_mcp_[0-9a-f]{32}` is malformed and gets 401 (`api_key_families.py:59-65`). That includes Firebase tokens, uppercase hex and trailing bytes.
- The lookup hash is `sha256_hex(token[8:])`, the hash of the 32-character hex secret without its prefix (`mcp_api_key.py:365-368`, `backend/utils/mcp_api_keys.py:18-22`). The raw secret never leaves the authenticator. Only this hash goes into `KeyRef.Hash`.

### Lookup (read-only)

The authenticator tracks `Fill`, which starts true. It is Python's `cache_available` (`mcp_api_key.py:372-399`). `Fill` becomes false when any of these happens:

- A marker read during this authentication returns unknown.
- The cache read fails (a Redis error).
- The nonempty cache entry is invalid UTF-8, invalid JSON or not a JSON object. A missing or empty entry triggers the legacy lookup. Invalid UTF-8 in that legacy value also disables fill.

Python returns `ApiKeyCacheReadMode.ERROR` in those cache cases (`backend/database/api_key_cache.py:81-117`).

1. **Read the marker** `api_key:revoked:mcp:{hash}` (`api_key_cache.py:39-60`).
   - A nonempty string or bytes means revoked: 401 unknown.
   - Nil means active.
   - Any other reply, or a read error, means unknown. Go sets `Fill=false`, skips the positive cache and goes to Firestore. If Firestore finds the key, the answer is 503 `auth_unavailable` (D5). If not, the answer is 401.
2. **If the marker is active, read `mcp_api_key_auth:{hash}`.**
   - The entry counts only if it is version 3 (`backend/database/api_key_metadata.py:7`) and passes `_valid_cached_auth_context` (`mcp_api_key.py:189-205`). That check requires:
     - `user_id` is valid.
     - `key_id` is a nonempty string.
     - `app_id` matches `[A-Za-z0-9][A-Za-z0-9_-]{0,127}` and contains no raw-key text.
     - The scopes normalize to a nonempty list and need no repair.
   - On a valid hit, read the marker again (`mcp_api_key.py:402-417`).
     - Revoked gives 401.
     - Active returns the principal with `Fresh=false`.
     - Unknown sets `Fill=false` and falls through to Firestore, where D5 applies.
   - A JSON object that fails validation is a plain miss with `Fill` unchanged. That covers a v1/v2 entry, a legacy `mcp_api_key:{hash}` uid-only entry, an entry with an empty scope list, and so on.
   - An unreadable entry, or one that is not a JSON object, is a miss with `Fill=false`.
3. **On a miss, query `mcp_api_keys where hashed_key == hash limit 1`.** Python bounds this read at 5 s (`backend/database/mcp_auth_read.py:20,61-63`). Go uses the same budget.
   - No document gives 401 unknown.
   - Read the marker again (`mcp_api_key.py:429-435`). Revoked gives 401. If this read, or any earlier marker read in this authentication, was unknown, the answer is 503 `auth_unavailable` (D5).
   - Refuse with 401 if `user_id` is not a trimmed, nonempty string free of raw-key text (`api_key_metadata.py:209-216`).
   - Refuse with 401 if `app_id` is present but invalid (`mcp_api_key.py:447-453`).
   - A missing `app_id` becomes `mcp-api`. That counts as a repair.
4. **Return** `Principal{Class: AuthMCPKey, Tenant: uid, Scopes: normalized (never nil), RateKey: "mcp:"+uid+":"+app_id+":"+key_id}`. This is the same subject as `check_api_key_rate_limit` (`endpoints.py:808-819`), with counter `rl:mcp:read:mcp:{uid}:{app}:{key}`.
   - Also return `Key: &KeyRef{ID, App, Hash, Fresh, Fill}`. `Fresh` is true only on the Firestore path.
   - `key_id` and `app_id` are always nonempty here, so Python's `unknown_app` and `Missing API key identity` branches cannot occur for MCP keys.

### Scope normalization (`backend/utils/mcp_scopes.py:26-44`, `backend/config/mcp_scopes.py:10-29`)

| Stored key | Effective scopes |
| --- | --- |
| `explicit_scopes: true`, list of supported scopes | That list, filtered to supported scopes, sorted, duplicates removed |
| `explicit_scopes: true`, scopes missing, empty, non-list or all unsupported | `Principal.Scopes = []string{}`, which is non-nil. Authentication succeeds on the Firestore path, and every route then answers 403. A cached entry with `[]` is invalid (`mcp_api_key.py:198`), so the request goes to Firestore. |
| Not explicit: scopes missing, `null`, `[]`, non-list, or any list | The 10 default scopes plus `people.cleanup` if requested, sorted. Both Slice 1 scopes are included. |
| Cache hit | Normalized as explicit (`mcp_api_key.py:190,409`) |

### Nil versus empty scopes

- `AuthMCPKey` never returns `Principal.Scopes == nil`. Every success path assigns a slice from normalization, and the explicit-empty case is `[]string{}`. A unit test asserts `Scopes != nil` on every authenticator success path: cache hit, Firestore explicit, Firestore explicit-empty, and Firestore default.
- **Required parity case:** a key stored with `explicit_scopes: true` and `scopes: []` calls each Slice 1 route. Python and Go both answer 403 `Insufficient permissions. Required scope: …`, and neither spends an `mcp:read` slot.
- The apix scope step treats `Principal.Scopes == nil` as `READ_ONLY_SCOPES` (`backend/utils/scopes.py:34-52`) **only when `Class == AuthDevAPIKey`**.
- `AuthFirebaseUser` is exempt. Its scopes are nil by contract (`internal/platform/apix/types.go:50`), and no scoped policy accepts it.
- For `AuthMCPKey` and every other scoped key class, nil scopes are denied with 403 (fail closed). A unit test feeds an `AuthMCPKey` principal with nil scopes to a `goals.read` route and expects 403 with no limiter call.

### Refusals

| Status | Detail | Reason | When |
| --- | --- | --- | --- |
| 401 | `Missing or invalid Authorization header. Must be 'Bearer API_KEY'` | `unauthenticated` | Step 1 |
| 401 | Wrong-family text (see above) | `unauthenticated` | `omi_dev_` token |
| 401 | `Malformed MCP API key. Expected omi_mcp_ followed by 32 hexadecimal characters; copy the full secret, not the displayed key prefix.` | `unauthenticated` | Shape check |
| 401 | `unknown_api_key_detail("mcp")` (`api_key_families.py:68-77`) | `unauthenticated` | Revoked, absent, bad uid or app, or the touch found the key deleted or revoked (`ErrKeyRevoked`) |
| 503 | `{"code":"auth_unavailable","retryable":true}`, `Retry-After: 1` | `auth_unavailable` | The Firestore lookup failed or timed out (D1). An unknown marker with the key present (D5). The touch saw an unknown marker (`ErrAuthUnavailable`, D5). |
| 403 / 503 | Shell gate responses (`internal/platform/apix/rules/respond.go:57-64`) | `account_deleting` / `gate_unavailable` | Step 3 |
| per fence | The fence owner's response | per fence | Steps 4–5 |
| 403 | `Insufficient permissions. Required scope: goals.read` or `…: action_items.read` | `forbidden` | Step 7, including explicit-empty and nil (non-dev) scopes |
| 429 | `Rate limit exceeded. Try again in Ns.` with `Retry-After`, `X-RateLimit-Limit` and `X-RateLimit-Remaining: 0` (`respond.go:70-77`) | `rate_limited` | Step 8 |
| 503 | `Rate limiter unavailable` | `limiter_unavailable` | Limiter down (fail closed) |
| 500 | Shell internal error | shell | The touch failed with a non-sentinel error |
| 422 | FastAPI query issues, including integers outside 64 bits (D6) | shell | Decode |
| 400 | The query and cursor details above | `mcp_bad_request` | Handler |
| 503 | `Action items aren't queryable right now because a search index is still being built. Retry in a few minutes.`, `Retry-After: 60` (`backend/utils/mcp_server/errors.py:100-105`, `mcp.py:170-187`) | `mcp_index_building` | The store reports a missing index |

## Ports (`internal/api/mcprest/ports.go`)

The unit imports only `apix`, `clock` and its own `rules`. Store rows cross the boundary as `map[string]any` (`Document`). `cmd/apid/mount_mcprest.go` adapts `goalstore` and `actionitemstore` to these ports. No unit imports another, and no adapter imports another.

```go
type Document = map[string]any

// Goals is implemented over goalstore by the binary (request goals-stored-list).
type Goals interface {
    // StoredList returns normalize_goal_storage rows, skip-on-error, second is_active
    // filter, stable newest-first sort; all fields, inside one fenced snapshot.
    StoredList(ctx context.Context, call apix.Call, includeInactive bool) ([]Document, error)
}

// ActionItems is implemented over actionitemstore by the binary (request action-items-sync-page).
type ActionItems interface {
    // List is the store's product-ordered list: Limit = page+1, Offset as given, no budget.
    List(ctx context.Context, call apix.Call, q ListQuery) ([]Document, error)
    // SyncPage is database/action_item_sync.py:28-78. resume is the raw (updated_at, id)
    // of the last stored row on the page, before any SimpleActionItem skip; present
    // only when a lookahead row exists.
    SyncPage(ctx context.Context, call apix.Call, since time.Time, after *Keyset, limit int) (rows []Document, resume *Keyset, err error)
}

// KeyUse is implemented by internal/adapters/mcpkeys.
type KeyUse interface {
    // Touch runs only when Principal.Key.Fresh is set. It is the handler's first
    // statement, before cursor decoding and before any store read. Any non-nil
    // error ends the request: no store read, no rows, no X-Next-Cursor.
    Touch(ctx context.Context, call apix.Call) error
}

var (
    ErrIndexBuilding   = errors.New("mcp: action-item index is building")       // 503 mcp_index_building
    ErrKeyRevoked      = errors.New("mcp: key revoked during touch")             // 401 unknown key
    ErrAuthUnavailable = errors.New("mcp: revocation state unknown during touch") // 503 auth_unavailable (D5)
)
```

`ListQuery{Completed *bool; DueStart, DueEnd *time.Time; Limit, Offset int}` and `Keyset{At time.Time; ID string}` are plain unit types. A store or touch error that is not one of the three sentinels reaches the shell unchanged. The shell turns `docstore.ErrOwnerDeleting` into its gate response and anything else into 500.

### Handler order

Each handler follows the same sequence.

1. If `Principal.Key.Fresh`, call `Touch`. On `ErrKeyRevoked`, return 401 unknown key. On `ErrAuthUnavailable`, return 503 `auth_unavailable`. On any other error, return it so it becomes 500. In every error case the handler returns before step 2.
2. Decode the cursor and apply the query rules (400).
3. Do the single store call.
4. Project the rows, skipping invalid ones, and set `X-Next-Cursor`.

**Required unit test (touch before read).** Fake `KeyUse`, `Goals` and `ActionItems` record calls into one shared log. For all three paths (goals, list, sync), the test asserts:

- `Touch` is logged before the first store call.
- `ErrKeyRevoked` gives 401, with zero store calls, an empty body and no `X-Next-Cursor`.
- `ErrAuthUnavailable` gives 503, with zero store calls.
- An arbitrary error gives 500, with zero store calls.
- `Fresh=false` makes no `Touch` call.

### `KeyUse.Touch`

This replaces the batch at `mcp_api_key.py:464-511`. Its inputs are `Principal.Tenant` and `Principal.Key{ID, App, Hash, Fresh, Fill}`. Steps in order:

1. **Grant read.** Run a fenced read of `users/{uid}/memory_control/app_key_memory_grants`.
2. **Existence read, on every `Fresh` path.** In one global transaction, read `mcp_api_keys/{key_id}`. This read always happens, including for keys that need a repair or have never been used. It costs 1 read. If the document is gone or the tenant or digest changed, end the transaction with no write and return `ErrKeyRevoked`. A deleted key is therefore refused even when the marker was not readable.
3. **Decide the write, in the same transaction, from the document just read.** Compute the repair set with the auth rules: document `id` differs from the doc id, `app_id` is missing, or the scopes need repair. Evaluate `_ensure_mcp_memory_grant`'s "is current" rule (`mcp_api_key.py:111-146`) against the grant from step 1 and that document's normalized scopes.
   - If any repair is needed, the grant is not current, or `last_used_at` is null: commit nothing, skip step 4 and go to step 5. Python repairs the key the next time it authenticates it (D2).
   - Otherwise, update **only** `{last_used_at: now}`. The touch never writes `id`, `app_id`, `scopes` or `explicit_scopes`. It never writes any value carried on the principal.
4. **Fill, only if `Key.Fill` is true.** Fill both positive-cache keys with Python's `_FILL_IF_ACTIVE` Lua script and a TTL of 3600 (`api_key_cache.py:25-31,74-78`).
   - The `mcp_api_key_auth:{hash}` value is `json.dumps` with Python's default separators and key order (`backend/database/redis_db.py:855-864`): `{"user_id", "scopes", "key_id", "app_id", "memory_grant_seeded": true, "auth_context_version": 3}`. Add `"agent": agent_for_key_name(name)` only when it is nonempty.
   - `scopes`, `app_id` and `name` come from the document read in step 2, not from the principal.
   - The legacy `mcp_api_key:{hash}` value is the uid.
   - When `Fill` is false, there is no EVAL. This matches Python, which skips the fill when `cache_available` is false (`mcp_api_key.py:492-503`). By the time a touch runs, an unknown marker has already been refused (D5), so in practice `Fill` is false only after a cache ERROR read.
5. **Final marker read**, on every path (`mcp_api_key.py:505-511`). Revoked returns `ErrKeyRevoked`. Unknown returns `ErrAuthUnavailable` (D5). A failed fill is not an error.

## Reads, writes and cost

Costs are per request. "Marker" means the apix gate's deletion-marker read.

| Path | Firestore reads | Firestore writes | Redis |
| --- | --- | --- | --- |
| Auth, cache hit | 0 | 0 | 3 GETs: marker, entry, marker. Python does 4 (`api_key_cache.py:81-92` re-reads the marker). |
| Auth, miss | 1 query (min 1 billed) | 0 | At most 3 marker GETs, plus the entry and legacy GETs |
| Touch, nothing to repair | 2: grant doc and key doc (in the transaction) | 1: key doc `last_used_at`, at most once per key per cache TTL | 1 EVAL (only when `Fill`) and 1 GET |
| Touch, repair needed or never used | 2: grant doc and key doc (existence) | 0 | 1 GET |
| Gate | 1 marker | 0 | 0 |
| Limiter | 0 | 0 | 1 counter |
| Goals | Goal count (min 1) plus 1 fence marker | 0 | 0 |
| Action-items list | At most 2,000 plus deleted slack, plus 1 fence marker. The same reader as `GET /v1/action-items`, without a budget. | 0 | 0 |
| Action-items sync | At most `limit+1` (501), plus 1 fence marker | 0 | 0 |

No route calls an LLM, the vector index or an external API. Go adds one Firestore read over Python per data route (the store's in-snapshot fence) and saves one Redis GET per cache hit.

## Implicit state

- **Revocation marker** `api_key:revoked:mcp:{hash}`. It has no TTL. It is written before the cache purge and before the key document is deleted (`redis_db.py:892-896`, `mcp_api_key.py:314-342`). It is the only thing that revokes a key immediately.
- **Positive cache** `mcp_api_key_auth:{hash}`. It holds JSON v3 with a 3,600 s TTL, containing `user_id`, `scopes`, `key_id`, `app_id`, `memory_grant_seeded: true`, `auth_context_version: 3`, and `agent` when the key's `name` maps to one (`redis_db.py:840-871`). The legacy entry `mcp_api_key:{hash}` holds only the uid. Go fills both or neither, and only when `Fill` is true.
- **Key document fields.**
  - `explicit_scopes` decides normalization.
  - A missing `app_id` means `mcp-api`.
  - `name` feeds `agent_for_key_name` (`mcp_api_key.py:468`).
  - A null `last_used_at` means the key was never used. It drives the first-use telemetry claim `mcp:key:first_use:{key_id}` (7 days, `mcp_api_key.py:469`, `redis_db.py:825-836`) and the app's "last used" display.
- **Shared `mcp:read` counter.** Go and Python share it: 300 per hour per key. Every MCP REST read and write that still runs on Python spends the same counter.
- **Cursors.** The kind is `rest_get_action_items`, and a cursor carries no expiry. The list fingerprint is computed over the JSON boolean or null `completed` and Python's `isoformat` strings for the dates. The sync fingerprint is computed over `updated_since.isoformat()`.
- **Sync feed.** Rows without `updated_at` are outside the feed. Hard deletes leave no row.
- **Goal documents.** Arbitrary stored fields pass through to the client.
- **Flags.** On every request, Python reads three flags:
  - The ladder flag `LADDER_V1_MCP_DAILY_CAPS_ENABLED` (`backend/config/ladder_v1.py:30-33`).
  - `DIRECTORY_ROUTING_MODE` (`backend/config/directory_routing.py:16-22`).
  - The cutover enforcement switch.

  Go reads none of them. While any of them is on in production, the matching gate blocks the ramp.

## Crash and race table

| State or interleaving | Go behavior |
| --- | --- |
| Key revoked before or while the authenticator runs | The marker is checked on entry, after a cache hit, after the Firestore read, and at the end of the touch. Any revoked read gives 401. |
| Key revoked after the last marker check | The touch has already run, so that one request finishes its reads. The window is one request, bounded by the `default_method` timeout. The next request gets 401. |
| Revoke deletes the key doc before or during the touch | The touch's transaction reads the doc on every `Fresh` path and finds it gone. The result is 401, no write and no store read. Python's batch `NotFound` gives the same result (`mcp_api_key.py:490-491`). |
| Fill racing a revoke | The Lua fill writes nothing once the marker exists, and Redis orders it after the marker SET. |
| Marker unreadable (Redis down) | No cache read and no fill (`Fill=false`). Firestore lookup: no document gives 401, and a document found gives 503 `auth_unavailable` (D5). If Firestore is also down, the answer is 503 `auth_unavailable` (D1). |
| Cache entry unreadable or not a JSON object | A miss with `Fill=false`. The touch skips the fill, matching Python's ERROR mode. |
| Cache entry a JSON object that fails validation (legacy, old version, empty scopes) | A plain miss. `Fill` is unchanged, so the touch refills it with a v3 entry. |
| Touch fails (revoked, unknown marker, or any other error) | The handler returns before any store read. It returns no rows and no cursor. |
| Crash after the touch commits, before the fill | The next request misses and touches again. Only `last_used_at` moves. |
| Cursor tampered with: bad base64, wrong `k`/`u`/`f`, bad position | 400 `Invalid cursor`. A forged position still reads only the caller's own tenant. |
| Cursor reused after an hour, a day or later | It has no expiry. Offset cursors can skip or repeat rows when the list has changed, matching Python. Keyset cursors resume exactly after `(updated_at, id)`. A row updated since then is emitted again later. |
| Cursor minted by Python and used on Go, or the reverse | The encoders are byte-identical. The pinned vectors check both directions. |
| Malformed row on a sync page | It is skipped from the body, but the cursor still advances past it, because the position is the last stored row. |
| Account deletion starts mid-sync | The next page gets the gate's 403. A page already admitted reads inside `ReadTenant`, which reads the marker in its snapshot and returns the shell's deleting response, not rows. |
| Account deletion during the touch | Go writes no tenant document. The key update is global, and deletion removes the key (`backend/services/users/account_deletion.py:116`), so the existence read refuses it. |
| Concurrent writes during a goals or list scan | One read-only snapshot per request. Python streams outside a transaction (D3). |
| Limiter unreachable | 503, fail closed. Python does the same (`endpoints.py:819`). |
| Process dies mid-response | Nothing durable was written on the data path. |

## Departures

| ID | Go | Python / reason |
| --- | --- | --- |
| D1 | A key lookup that fails or times out answers 503 `auth_unavailable` with `Retry-After: 1`. | Python lets the exception become a 500. |
| D2 | The touch runs after admission, and only for `Fresh` keys. It writes `last_used_at` only for keys that need no repair and have been used before. For any other key it checks existence and writes nothing. Refused requests do not update `last_used_at`. Legacy-key repair and first-use telemetry stay with Python until the [product-event request](requests/key-first-use-event.md) lands. | A key used only on Go routes keeps its stored `last_used_at`, so the ramp waits on that request. |
| D3 | Goal and action-item reads take one fenced snapshot. | Python streams outside a transaction. |
| D4 | A cache hit reads the marker twice, not three times. | `read_context` re-reads the marker. |
| D5 | An unknown revocation-marker reply during authentication, with the key document found in Firestore, or during the touch, answers 503 `auth_unavailable` with `Retry-After: 1` (fail closed). | Python reloads without the positive cache and lets the Firestore record decide (`mcp_api_key.py:384-389,432-433`). Go applies D1's rule to every unknown auth dependency. |
| D6 | `limit` or `offset` that does not fit in a signed 64-bit integer answers 422. **Required parity case**, pinned as an expected divergence: `limit=10**30`. Python answers 200 with a page of at most 500 rows. Go answers 422. | Python ints are unbounded, so `min(limit, 500)` clamps. |

## Subtract

### Python dead code (separate cleanup PR on `main`, not in this lane)

| Symbol | Where | Evidence at `eac3c43b5b1d` |
| --- | --- | --- |
| `get_uid_from_mcp_api_key` | `backend/dependencies.py:94-131` | No route depends on it. It is named only in a comment (`backend/utils/mcp_server/transport.py:538`), a docstring (`dependencies.py:141`), epics docs and tests. |
| `get_user_id_by_api_key` | `backend/database/mcp_api_key.py:345-352` | No caller outside tests and docs. |
| `get_user_and_scopes_by_api_key` (MCP) | `backend/database/mcp_api_key.py:526-527` | Its only caller is the dead function above. The dev-key function of the same name is live. |
| `get_cached_mcp_api_key_user_id`, `get_cached_mcp_api_key_auth_context` | `backend/database/redis_db.py:874-878,886-889` | They call only each other. No caller outside tests. |
| `MCP_FULL_ACCESS_SCOPES` re-export | `backend/database/mcp_api_key.py:36` | Only `tests/unit/test_api_key_listability_contract.py` imports it from this module. |

### Wave-4 non-goals (stay Python)

- **Hosted JSON-RPC transport.** `GET`, `POST` and `DELETE` on `/v1/mcp`, `/v1/mcp/` and `/v1/mcp/sse` (`backend/routers/mcp_sse.py:107-148`), plus `GET /v1/mcp/sse/info` (`:250`).
- **OAuth server and `AuthMCPOAuth`.**
  - `/.well-known/oauth-protected-resource*`, `/.well-known/oauth-authorization-server` and `/.well-known/openai-apps-challenge` (`mcp_sse.py:158-188`).
  - `GET`/`POST /authorize` and `POST /token` (`:193-244`).
  - `GET /v1/mcp/oauth/grants` and `DELETE /v1/mcp/oauth/grants/{grant_id}` (`mcp.py:235-243`).
- **Profile.** `GET /v1/mcp/profile` (`mcp.py:363`, helper `:339`).
- **Slice 2 and later reads.** Memories (`mcp.py:399,418`), conversations (`:576,777,804,853`), chat (`:1140`), people (`:1186`), screen activity (`:1253`) and daily summaries (`:1301`).
- **Every write, search and LLM tool.**
  - Memories POST, DELETE and PATCH (`:258,293,310`).
  - Action-item search, create, complete, update and delete (`:1045-1099`).
  - People rename and dismiss (`:1212,1233`).
  - All of `backend/utils/mcp_server/`.
- **Key management** under `/v1/mcp/keys*` (`backend/routers/api_key_management.py`).

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [apid-registration](requests/apid-registration.md) | `gp-00-captain` | Mount and `AuthMCPKey` registration |
| [fence-gates](requests/fence-gates.md) | `gp-28`, `gp-33`, `gp-27`, captain | Ramp (G1, G2, L1) for `AuthMCPKey` routes |
| [apix-scope-step](requests/apix-scope-step.md) | `gp-01-apix` | Mount (scope step, nil rule, `KeyRef`, `Fence` slot) |
| [docstore-mcp-keys](requests/docstore-mcp-keys.md) | `gp-00-captain` | Authenticator and touch |
| [goals-stored-list](requests/goals-stored-list.md) | `gp-25-goals` | `GET /v1/mcp/goals` |
| [action-items-sync-page](requests/action-items-sync-page.md) | `gp-16-actionitems` | `GET /v1/mcp/action-items` |
| [route-policy-manifest](requests/route-policy-manifest.md) | Python owner (separate `main` PR) | `CheckPolicies` |
| [key-first-use-event](requests/key-first-use-event.md) | `gp-14-telemetry`, captain | Ramp (D2) |
