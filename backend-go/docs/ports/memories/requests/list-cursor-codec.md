# Memory list cursor codec (`uml` v3, `umh` v1)

Slice 2a needs a Go codec that is byte-for-byte compatible with Python. A cursor minted by either runtime must decode on the other, because clients can hit Python and Go on consecutive pages while traffic moves.

Python references (origin/main `dd00a6c55f0f`):

- `backend/utils/memory/universal_list_cursor.py` (the whole file)
- `backend/routers/memories.py:198-282`

## Shared primitives

- `b64(x)` is URL-safe base64 with `=` padding stripped. To decode, add padding back up to a multiple of 4.
- `canonical_json(obj)` must equal Python `json.dumps(obj, sort_keys=True, separators=(',', ':'))`, so Go's `encoding/json` cannot be used as-is:
  - Keys are sorted by Python string order (code points), at every nesting level.
  - Non-ASCII is escaped as lowercase `\uXXXX`, with surrogate pairs above the BMP (`ensure_ascii=True`).
  - `<`, `>` and `&` are **not** escaped.
  - `None` is `null`, `True` is `true`, and integers are written in plain decimal.
- `sig(segment) = b64(HMAC-SHA256(secret, ascii(segment)))`, where `secret` is the UTF-8 bytes of `MEMORY_V3_CURSOR_SECRET`. An empty secret means the cursor is unavailable:
  - `uml`: `MemoryBackingStoreUnavailable("Memory cursor unavailable")`, which takes the route's offset fallback;
  - `umh` decode: `400 invalid_or_stale_cursor:missing_secret`;
  - `umh` encode: no next cursor is emitted.
- `TTL` is the integer value of `MEMORY_V3_CURSOR_TTL_SECONDS`, with a minimum of 1. A missing or invalid value means 86,400.
- Signatures are compared in constant time.
- Go accepts a token only if it is three `.`-separated parts and each part uses only the base64url alphabet. Anything else is `malformed_cursor`.

## `uml` v3 payload (`GET /v3/memories`)

Token: `uml.<b64(canonical_json(payload))>.<sig>`.

| Key | Type | Notes |
| --- | --- | --- |
| `schema_version` | int `3` | |
| `source` | `"universal_mixed_list"` | |
| `read_mode` | `"newest_first_mixed"` | |
| `uid` | string | must equal the authenticated uid; otherwise `uid_mismatch` |
| `include_archive`, `include_pending_processing` | bool | must equal the request; otherwise `*_mismatch` |
| `device_scope` | string | must equal the resolved scope; otherwise `device_scope_mismatch` |
| `client_device_id` | string or null | compared after mapping `""` to null; a difference is `device_scope_mismatch` |
| `canonical`, `canonical_scan`, `historical`, `historical_updated_scan`, `historical_created_scan` | keyset or null | keyset rules below |
| `canonical_exhausted`, `historical_updated_exhausted`, `historical_created_exhausted` | bool | |
| `view` | string | a missing value means `released`; a mismatch is `view_mismatch` |
| `as_of` | string or null | compared only when the request supplies one |
| `expires_at_epoch_seconds` | int | `now > exp` is `cursor_expired` |

**Keyset.** A keyset is `{updated_at_us: int ≥ 0, memory_id: non-blank string}` with an optional `index_window_cursor`, a string of at most 4096 characters.

**Required keys.** These keys must be present: `canonical_scan`, `historical_updated_scan`, `historical_created_scan`, `include_pending_processing`, `historical_updated_exhausted` and `historical_created_exhausted`.

**Retired keys.** These are rejected as malformed:

- `historical_scan_offset` or `historical_exhausted` at the top level;
- `updated_at_ms` inside any keyset.

**Check order.** Decode checks run in Python's order, and the first failure decides the reason:

1. prefix and part count;
2. signature;
3. JSON;
4. version, source and mode;
5. required keys, then retired keys;
6. `expires_at` type;
7. field parse;
8. expiry;
9. uid;
10. archive;
11. pending;
12. scope;
13. device;
14. view;
15. as_of.

**Route mapping.** The route returns every failure as `400 invalid_or_stale_cursor:<reason>`. The route's lever fallback then applies: see DESIGN-SLICE-2.md, "GET /v3/memories".

**Window cursors.** With `memory_list_index_window` on, `validate_window_cursors(state, uid)` must also pass; otherwise `400 invalid_or_stale_cursor:index_window`. The `index_window_cursor` strings are opaque here, and their format belongs to the memory list index (`database/memory_list_index.py`). Go must port that validator together with this codec.

## `umh` v1 payload (`GET /v3/memories/ledger-history`)

Token: `umh.<b64(canonical_json({expires_at, memory_id, uid, updated_at, v}))>.<sig>`.

**Fields.**

- `v`: `1`.
- `uid`: must equal the caller's uid.
- `updated_at`: Python `datetime.isoformat()` of a timezone-aware value: `YYYY-MM-DDTHH:MM:SS[.ffffff]+HH:MM`. Microseconds are omitted when they are zero. UTC is written `+00:00`.
- `memory_id`: non-blank and containing no `/`.
- `expires_at`: int.

**Errors.** Any failure is `400 invalid_or_stale_cursor:{malformed_cursor|invalid_signature}`.

## Lever bucket

`firestore_read_levers.lever_enabled('memory_list_index_window', uid)` is on when `cohort_bucket("memory_list_index_window:" + uid)` is below the lever's percentage in `FIRESTORE_READ_LEVERS`. A JSON value that is missing or invalid uses the module defaults. Go ports `config/policy/batch.cohort_bucket` with golden vectors.

## Golden vectors

The recorder emits JSON fixtures produced by the Python functions under a fixed secret and clock:

- one `uml` token for each combination of scope (`all`, `current`, `explicit`), archive (true or false) and keyset fill (empty, partial, full with an index window);
- `umh` tokens for UTC and non-UTC offsets, and for zero and non-zero microseconds;
- one rejected token for each reason above;
- lever buckets for 32 synthetic uids.

Go tests must reproduce every token byte for byte and every rejection reason. Use synthetic uids only.
