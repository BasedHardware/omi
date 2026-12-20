DESIGN: Build the conversation view from a tenant-fenced snapshot and expose it through typed read routes.

Python reference `BasedHardware/omi origin/main` at `27e89f32a434a2118b38613f0d9fd05562c38cf1`. Production configuration and remote flag values were outside the lane's read scope.

## D4 admission

Only count and hidden-noise-counts are pure reads. List and detail can persist
paid lock recovery and invalidate credits. Photos, transcripts, recording and
shared detail inherit that behavior through _get_valid_conversation_by_id.
Detail can also trigger first-open work. Keep those six GETs out of the read-only
mount even though the staged projections do not perform the repairs.

Effect covers the application handler. Python's shared get_current_user_uid
dependency can separately record the platform and device and initiate recovery.
The Go read shell does not reproduce those writes. A cutover must account for
that difference across all authenticated units.

## Python behaviour being replaced

| Method | Path | Python line | Auth class | Owner |
| --- | --- | --- | --- | --- |
| GET | `/v1/conversations/live` | conversations.py:231 | Firebase / admin impersonation | Read |
| POST | `/v1/conversations` | conversations.py:689 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/finalize` | conversations.py:951 | Firebase / admin impersonation | Finalization |
| GET | `/v1/conversations/{conversation_id}/finalization` | conversations.py:1068 | Firebase / admin impersonation | Finalization |
| POST | `/v1/conversations/{conversation_id}/reprocess` | conversations.py:1102 | Firebase / admin impersonation | Generation |
| GET | `/v1/conversations` | conversations.py:1434 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/hidden-noise-counts` | conversations.py:1744 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/count` | conversations.py:1772 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/{conversation_id}` | conversations.py:1831 | Firebase / admin impersonation | Read |
| PATCH | `/v1/conversations/{conversation_id}/title` | conversations.py:1914 | Firebase / admin impersonation | Write |
| DELETE | `/v1/conversations/{conversation_id}/calendar-event` | conversations.py:1923 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/calendar-event` | conversations.py:1961 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/calendar-event/auto-link` | conversations.py:2022 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/capture-group/separate` | conversations.py:2086 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/summary` | conversations.py:2101 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/segments/text` | conversations.py:2120 | Firebase / admin impersonation | Write |
| GET | `/v1/conversations/{conversation_id}/photos` | conversations.py:2136 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/{conversation_id}/transcripts` | conversations.py:2146 | Firebase / admin impersonation | Read |
| DELETE | `/v1/conversations/{conversation_id}` | conversations.py:2156 | Firebase / admin impersonation | Write |
| GET | `/v1/conversations/{conversation_id}/recording` | conversations.py:2519 | Firebase / admin impersonation | Read |
| PATCH | `/v1/conversations/{conversation_id}/events` | conversations.py:2529 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/action-items` | conversations.py:2549 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/action-items/{action_item_idx}` | conversations.py:2637 | Firebase / admin impersonation | Write |
| DELETE | `/v1/conversations/{conversation_id}/action-items` | conversations.py:2674 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/segments/{segment_idx}/assign` | conversations.py:2789 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/assign-speaker/{speaker_id}` | conversations.py:2814 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/segments/assign-bulk` | conversations.py:2849 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/visibility` | conversations.py:2873 | Firebase / admin impersonation | Write |
| GET | `/v1/conversations/{conversation_id}/share-recipients` | conversations.py:2911 | Firebase / admin impersonation | Read |
| POST | `/v1/conversations/{conversation_id}/share-email` | conversations.py:2923 | Firebase / admin impersonation | Write |
| PATCH | `/v1/conversations/{conversation_id}/starred` | conversations.py:3077 | Firebase / admin impersonation | Write |
| GET | `/v1/conversations/{conversation_id}/shared` | conversations.py:3090 | Public | Read |
| POST | `/v1/conversations/topic` | conversations.py:3144 | Firebase / admin impersonation | Generation |
| POST | `/v1/conversations/search` | conversations.py:3258 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/{conversation_id}/suggested-apps` | conversations.py:3413 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/{conversation_id}/analytics` | conversations.py:3472 | Firebase / admin impersonation | Read |
| POST | `/v1/conversations/{conversation_id}/test-prompt` | conversations.py:3490 | Firebase / admin impersonation | Generation |
| POST | `/v1/conversations/merge` | conversations.py:3532 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/summary/open` | conversations.py:3573 | Firebase / admin impersonation | Generation |
| GET | `/v1/conversations/{conversation_id}/summary/stream` | conversations.py:3598 | Firebase / admin impersonation | Stream |
| GET | `/v1/conversations/{conversation_id}/summary/wait` | conversations.py:3667 | Firebase / admin impersonation | Read |
| GET | `/v1/conversations/{conversation_id}/summary/live-catchup/stream` | conversations.py:3714 | Firebase / admin impersonation | Stream |
| GET | `/v1/conversations/{conversation_id}/recording-speakers` | recording_speakers.py:37 | Firebase / admin impersonation | Read |
| PATCH | `/v1/conversations/{conversation_id}/recording-speakers` | recording_speakers.py:57 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/{conversation_id}/mutations` | conversation_mutations.py:18 | Firebase / admin impersonation | Write |
| POST | `/v1/conversations/task-presence` | conversation_tasks.py:25 | Firebase / admin impersonation | Read |
| POST | `/v1/conversations/with-tasks/page` | conversation_tasks.py:45 | Firebase / admin impersonation | Read |

Pass 2 stages owner detail, bounded list, count and noise buckets, photos, diagnostic transcripts, recording presence, shared reads and both folder views. Live and admission projections, recipient access, analytics, recording speakers and task-presence reads remain with Python. Transcript search needs the serving index client and fenced reauthorization. Finalization, generation and streams stay with their current owners.

## Reads and writes

The first slice reads `account_deletions/{uid}`, `users/{uid}/deleted_conversations/{id}` and `users/{uid}/conversations/{id}` inside one read-only transaction. No writes, Redis, paid calls, queue work, or external calls in that slice. Standard multipart detail reads referenced Firestore parts inside the same transaction and verifies each content address before decoding.

| Field or group | Stored type | Presence and protection | Writer |
| --- | --- | --- | --- |
| id, source, status, visibility | string | id required on the wire, source/status/visibility default for old rows | API, sync, finalization |
| created_at, started_at, finished_at | timestamps | created_at required, start/end nullable | API, sync, finalization |
| folder_id | string | optional, plaintext metadata | folders API |
| deleted, recording, discarded, is_locked | bool | old rows omit them | API, sync, finalization |
| data_protection_level | string | optional on legacy rows, controls opening | API, sync, finalization |
| structured | map | required logical model, text and nested note fields may be protected | API, sync, finalization, batch |
| transcript_segments | array, bytes or reference map | optional inline array of segment maps, compressed bytes, Firestore multipart manifest or object pointer | sync, finalization, batch |
| transcript_segments_compressed | bool | optional, false on legacy rows | API, sync, finalization |
| sync_bridge_pending, sync_merged_into | map, string | optional sync custody metadata | sync |
| finalization_job_id, finalization_revision, sync_content_revision | string, integers | optional revision and ownership metadata | finalization, sync |
| updated_at | clock timestamp | wire projection from Firestore snapshot update time | Firestore |

Deferred fields need their own storage and wire review before projection. Transcript pointers and multipart reads are described by `backend/database/transcript_pointer.py:213,295,588` and `backend/database/transcript_multipart.py:116`. The draft refuses unsupported protection, codecs and object pointers.

## Cost per unit

| Request | Python static work | Go design |
| --- | --- | --- |
| Detail | parent lookup, photo scan, optional parts or object read and finalization admission | up to three document reads for the initial inline slice, no writes |
| List | index page, scan continuation, optional projections, bounded by time and document limits | bounded index scan and fence reads, quantify per case when ported |
| Count | `count()` with the list filters, less `count_hidden`: layer counts (or filtered layer streams of at most 10,001 rows, 503 past 10,000), deleted and duplicate streams, a one-row hold probe and a hold stream | the same queries, projections and limits in the request's one fenced snapshot, through `TenantReadTx.CountChildrenOrdered` and `StreamChildren`; no tombstone-marker or `sync_merged_into` checks, as Python has none. Python's 503 has its own reason, `conversation_count_scan_budget` |
| Hidden-noise counts | one `discarded == true` stream by `created_at` descending, `limit(1001)`, row-field filters with Python truthiness | the same stream; no tombstone reads; `truncated` past 1,000 rows |
| Transcripts | parent plus optional part reads or one object read | fenced parent plus named parts, or a validated object reader and revision recheck |
| Folder page | folder equality, optional discarded equality, created_at descending and document name descending, offset + limit | same bounded index window plus tombstones and account gate |

`backend/utils/other/list_budget.py` bounds time and document work. `backend/config/firestore_read_levers.py` governs query and hydration choices. Consult the index registry before adding a query. Validate serving cost with Firestore reads per successful request by route and compare with `omi_api_request_seconds` p95 when a replacement is authorized.

## Implicit state

Detail can heal a locked record, enrich on open, recover an outline in a background task, translate a page and project current batch admission (`backend/routers/conversations.py:303,1840-1910`). The initial read does no repair, opens no job and maintains no cache. Lists can use persisted bookmarks, visibility counters, and cached projections. Those paths stay with Python until their invalidation and revision contracts are implemented. The scoped photo route returns stored photo metadata and the recording route returns only a presence boolean (`backend/routers/conversations.py:2136,2519`). Photo image delivery is a separate route. Missing optional typed metadata must use wire defaults. Unknown protected shapes fail closed.

## Crash and race table

| Interleaving | Durable authority | Result and retry |
| --- | --- | --- |
| Finalization advances while reading | parent snapshot and finalization receipt | initial slice only serves completed supported rows; pending rows need the hold projection |
| Deletion between list and detail | tenant tombstone plus parent soft-delete state | detail reads a new snapshot and returns 404 |
| Account deletion starts mid-read | account marker and transaction snapshot | denied if marker blocks at snapshot; retry observes the new marker |
| Part retires or rewrites | manifest and named parts in one snapshot | an in-flight read sees one revision and a retry sees the new snapshot |
| Parent revision moves before transcript read | parent revision and same snapshot | inline data cannot mix revisions; verify multipart separately |
| Locked row | persisted lock | 402; entitlement repair remains with its owner |
| Shared visibility revoked | current visibility in the fenced owner snapshot | the next read refuses the stale Redis candidate |

## Departures from Python

- `conversations-read-detail-protection-unavailable` (D5). Detail refuses protected forms the staged decoder cannot open.
- `conversations-read-detail-locked`. The draft uses the persisted lock without a GET repair at `backend/routers/conversations.py:320`.
- `conversations-read-detail-unsupported-shape`. The draft fails closed on shapes needing a projection or side effect from `backend/routers/conversations.py:1852-1910`.

## Decision

Use a shared typed renderer over one Firestore snapshot, called by both the route and folder embedding. Rendering independently in the two route families would duplicate defaults and make safety rules diverge. Keep protected decoding behind the adapter and pass only supported read-model fields to the wire renderer. No frozen routes or generated code are moved.

The draft is ready for integration review after recording the remaining replay differences. The [oracle](ORACLE.md) tracks replay and adapter evidence.

## Committed conversation view

`conversationviews.RenderCommitted(fields map[string]any, opts RenderOptions) (map[string]any, error)`
takes the Firestore field map after the caller's fenced mutation commits. R1
uses the owner projection. R2 sets `ApplyHold` to hide a bare fallback title.
The write route owns the `{"status":"Ok","conversation":…}` envelope. Pass
the server commit timestamp as `Version` when available. Without it the
wire revision is null. The pre-write version or a request clock is not a
commit timestamp.

Supply already-hydrated standard transcript rows in `Segments` when the
document holds a multipart reference. Supply `Photos` for a row marked
`has_photos`. `AppResults` can replace inline app results. The adapter
validates those inputs without I/O and uses the read unit's wire renderer.
Protected rows and batch holds requiring live admission or deadline
projection are outside the supported slice. The current write store does
not return commit metadata, so exact mutation timestamp parity still
requires a write-side change.

Folders uses `(*conversationviews.Store).One` and `InFolder` through its
existing `Views` port. The folder list renders the fenced scan snapshot
and keeps stored timing fields, with nulls where they are absent. The move
view uses the hydrated owner projection. Binaries can use the committed
projector to fill the write and Wave 3 units' own ports. API units cannot
import their peers, and storage adapters cannot import peer adapters.
