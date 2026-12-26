# gp-chat-read

The dark unit covers the GET decorators in the two requested routers at
`db62e623563416e09f8a24ce0e7609cbd394c832`. No binary mounts it.
All Python paths below are relative to the repository root.

| Method | Path | Effect | Python |
| --- | --- | --- | --- |
| GET | `/v2/messages` | `EffectReadWithCache` | backend/routers/chat.py:376-422 |
| GET | `/v2/messages/shared/{token}` | `EffectPureRead` | backend/routers/chat.py:1845-1881 |

The only route in backend/routers/desktop_chat.py:1969 is POST completions.
Initial messages and file uploads are POSTs at backend/routers/chat.py:366,1533.
Session list/get, desktop history, reconciliation and counts belong to another
router at backend/routers/chat_sessions.py:138,149,215,239,382. Keep those
contracts separate from the session selection performed by message history.

Before the shared link gets traffic, it must apply the same text cut as
backend/utils/chat_screen_text.py. Owner history keeps the full text.

## Implicit state

* History accepts Firebase users and the admin-key-with-UID form
  (backend/utils/other/endpoints.py:181-193,312-336). The shell must gate
  deletion. The Python dependency checks cutover, routing and BYOK, records
  platform and device activity, may recover content and loads rollout cohorts
  (backend/utils/other/endpoints.py:356-409). These are shared authentication
  concerns. This unit performs no registration or recovery. If a future mount
  performs activity writes, it must classify that flow as a mutation.
* History can populate a derived signed URL cache. Files and desktop attachment
  and resource metadata use the same owner check. Reject foreign paths, empty
  components and traversal, including URL-encoded GCS paths. Unrelated URLs
  pass through. A signing failure empties a file thumbnail or removes the
  metadata key (backend/utils/other/chat_file_thumbnails.py:43-130,184-259).
  Supply the configured bucket and a Sign port at wiring time. The unit enforces the
  48-hour reuse floor and a six-day TTL less one second. The signer owns V4 credentials and the six-day signature. Bind the best-effort
  cache under `urls:chat_files/{bucket}/{path}`
  (backend/utils/other/chat_file_thumbnails.py:28-40,131-180 and
  backend/database/redis_db.py:508-524). Tests supply a local signer.
* The public route has no authentication gate. Redis GET of
  `chat_share:{token}` is the sole grant and does not extend its 30-day TTL
  (backend/database/redis_db.py:1491-1504). Missing, invalid or failed Redis
  reads map to 404 as in backend/database/redis_db.py:145-160. Pin liveness to
  the request and the tenant to the grant UID. Read the deletion marker even
  for an empty ID list. Blocked owners return the expired-link 404. A failed
  owner check returns 503. This unit also uses 503 for a failed shared snapshot.

## Selection and wire format

History takes the last query value, then `app_id or plugin_id`, then maps
empty and literal `null` to the main chat. A nonempty `chat_session_id` must
exist under the caller or returns 404. A session selects messages solely by
session ID. Otherwise look up the newest matching plugin session by creation
time and descending document key. Fall back to ascending key if there are no
dated sessions. Use its stored ID, falling back to plugin equality if absent
(backend/utils/chat_session_target.py:14-28,51-58,
backend/database/chat.py:810-889 and
backend/database/firestore_index_registry.py:1498-1516).

Limit defaults to 100 and accepts 1 through 1000. Offset defaults to zero and
must be nonnegative. Invalid input returns 422. There is no wire cursor. Scan
creation time and path descending, resuming exclusively after both fields.
Request at most 100 rows, initially only the needed count. Automatic rows
consume no budget. Reported boolean true consumes scan budget but no visible
offset. Stop after offset + limit + 1000 nonautomatic rows at most
(backend/database/chat.py:53-85,332-417). Malformed visible rows can shorten
the page because validation follows selection. Hydrate only the page, keeping
ID order and duplicates, omitting missing references and projecting summaries
and files (backend/database/chat.py:418-451, backend/models/chat.py:28-36,364-405).

Message fields and model defaults follow backend/models/chat.py:18-26,409-535,
560-644. Omitted optional scalars become JSON null. Empty collections and
empty history serialize as [] and the app/plugin fields mirror each other.
Legacy metadata can supply content blocks. Unknown top-level fields are dropped.
Metadata rewritten after signing uses Go JSON spacing and key order. The Go
validators target Firestore field types and common legacy coercions, without
replicating every Pydantic coercion. Enhanced text uses the owner-specific
crypt.Codec and retains the original on decode failure, matching ordinary
reads (backend/database/chat.py:111-136, backend/database/helpers.py:193-238,
backend/utils/other/portability_read.py:52-63).

Public lookup uses stored message id equality and limit one, preserving grant
order and duplicates and skipping missing or malformed messages without the
history visibility filter (backend/database/chat.py:585-600). Only id, text,
sender and created_at leave the unit, alongside sender_name and the returned
count (backend/routers/chat.py:211-222,1863-1881). No matches produce
`{"messages":[],"count":0}` plus sender_name. Timestamps use ISO 8601 with six
fractional digits when microseconds are nonzero. UTC history uses Z and public
isoformat uses +00:00. Numeric input above 20 billion in absolute value is
milliseconds, otherwise seconds. No epoch numbers are emitted as created_at.
A missing required message timestamp invalidates the row.

## Wiring and metering

The base classifies internal/store as a family. Its import rules prevent
direct docstore, redisx and apix imports. Pass `Bind(store.ReadTenant)`,
`redis.Get` and `docstore.ErrOwnerDeleting` to Reader. The generic binding
checks the concrete TenantReadTx, GroupScan and ScanRow shapes at compile
time. Platform layout changes require updating that binding. The test kit
demonstrates composition with apixtest and apitest. Hand private calls directly
to History. For Shared wrap the request lifetime with the grant tenant.
Provide a deployment-validated codec. No storage or signing credentials
are read by this package.

Use a docstore opened with platform Accounting enabled. Each request reads
one deletion marker per snapshot attempt. History reads one explicit session
or one to two current-session queries, bounded message pages, then one Get
per distinct file and conversation key including misses. Each share ID costs
one query. All use TenantReadTx.Get or ScanChildren. The RPC accounting layer
charges returned documents, missing lookups and the empty-query minimum
(internal/platform/docstore/accounting.go:87-128 under backend-go).
There is no second application counter. TestReadCounts checks query sizes and
lookup deduplication. The emulator bench does not install production metrics.

## Crash and race table

| Boundary | Observable outcome |
| --- | --- |
| Token expires before Redis GET | 404. A grant read just before expiry completes against its captured IDs. |
| Deletion races the read | Marker and all user reads share one read-only snapshot. A later request observes a newly committed block. |
| Concurrent message edit or session switch | One snapshot per response. Separate offset requests may shift under concurrent writes. |
| Failure during scan or hydration | No partial response or writes. Retry starts at the requested offset. |
| Signing or response interrupted | A derived URL may remain cached. No durable chat state changes. |
