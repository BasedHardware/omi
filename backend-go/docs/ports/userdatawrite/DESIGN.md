# gp-userdata-writes

> Historical design. The unmounted unit and adapter were removed in SCA-10981. See the Python regression in [action-delete](../../../parity/corpus/action-delete/action-delete-siblings.json).

Dark unit. Source paths below are relative to backend at origin/main c0e42f22ada2.
The base db62e6235634 and main have appscatalog, desktop, edge and updates.
Only edge/routes.go:66 touches these prefixes (retired POST /v3/memories/{memory_id}/use).
Compared method and full template, including constructed goal paths, against
2c9d653dd448 (W5) and 127e30db8451 (W6). Parameter names do not distinguish routes.

|Method|Path|Python router and line|
|---|---|---|
|POST|/v3/memories/batch|routers/memories.py:545|
|POST|/v3/memory-imports/batch|routers/memories.py:653|
|POST|/v3/memories/review-queue/{review_id}/resolve|routers/memories.py:1001|
|DELETE|/v3/memories/batch|routers/memories.py:1034|
|DELETE|/v3/memories/{memory_id}|routers/memories.py:1075|
|DELETE|/v3/memories|routers/memories.py:1093|
|POST|/v3/memories/{memory_id}/review|routers/memories.py:1116|
|POST|/v3/memories/{memory_id}/revert|routers/memories.py:1136|
|PATCH|/v3/memories/{memory_id}|routers/memories.py:1161|
|PATCH|/v3/memories/{memory_id}/visibility|routers/memories.py:1198|
|PATCH|/v3/memories/{memory_id}/read|routers/memories.py:1243|
|PATCH|/v3/memories/{memory_id}/baseline|routers/memories.py:1271|
|DELETE|/v1/conversations/{conversation_id}/action-items|routers/action_items.py:1004|

## Exclusions

* W5 folders/routes.go:32-48 owns routers/folders.py:58,86,109,132,175,202 (all six).
  W5 goals/unit.go:27-33 owns routers/goals.py:74,88,120,143,163,194,225,242,265
  (all nine). Advice at 283 and 296 is GET. Line 331 invokes generation.
* W6 actionitems/unit.go:111-146 owns routers/action_items.py:209,259,376,762,845,898,
  921,1028,1103,1151. Lines 135-138 register conversation GETs only.
* W6 pilot/unit.go:44 reserves routers/memories.py:480 as a fixture. Line 441 is
  return-only extraction. W5 memories/unit.go:32 owns GET review detail.
  There are 41 POST/PATCH/DELETE decorators, 26 reserved, two generation endpoints
  and 13 distinct registrations.

## Implicit state

The authenticated tenant scopes every document under users/{uid}. The shell owns
deletion admission and per-UID hourly quotas (utils/rate_limit_config.py:212-230).
The transaction also reads account_deletions. Commands never accept an owner.
Batch caps precede deduplication (routers/memories.py:177-181,266-282).
Promotion holds review, lock and read flags (utils/memory/canonical_memory_adapter.py:488-522).
Import identifiers follow database/memory_imports.py:37-87 and database/document_ids.py:11.
Summary storage omits raw content. Timeout threshold is config/memory_confidence.py:23.

## Crash and race table

|Boundary|Outcome|
|---|---|
|Validation or owner fence fails|No data or downstream effects|
|Concurrent edits or import retry|Firestore reruns reads before writes. The final attempt alone supplies effects|
|After commit before notification|Documents persist. Cache and downstream work may be missed|
|Retry revert|Stable operation and selected history identify the append. A superseded retry conflicts|

## Side-effect ledger


|Operation|State and effects|
|---|---|
|Create|Write memory_items, retaining manual attribution. Suppress per-file onboarding imports. Public batches flag persona work (routers/memories.py:578-646).|
|Import|Write memory_import_artifacts and memory_import_runs with deduplication. No memory or projection (database/memory_imports.py:90-185).|
|Review resolution|Compare canonical source revision, commit and hash before changing source and memory_review_queue together. Reject/drop remove content. See database/review_queue.py:826-899,1023-1109.|
|Edit and revert|Append ledger replacements and close prior tails. Read back the current append on replay (utils/memory/memory_service.py:2176-2207,2399-2436).|
|Review, baseline, read, visibility|Update promotion flags or visibility. Post-commit notification identifies prompt invalidation, feedback and persona work (utils/memory/memory_service.py:4245-4313 and routers/memories.py:1126-1133,1234-1240).|
|Delete|Validate the full explicit list first. Replace each selected document with a content-free tombstone. Default scope preserves archive (utils/memory/memory_service.py:4421-4488,4584-4608).|
|Conversation delete|Check conversation, delete matching action_items, bump ail:ver:{uid} with seven-day TTL. Notify for vector and proactivity cleanup (database/action_items.py:1761-1790 and database/action_items_cache.py:65-67,106-122).|

Bulk clear and conversation delete commit pages of 499 with a document cursor.
A later page failure leaves earlier pages committed. Explicit ID batches fit
one transaction. Retry of a bulk operation starts from the beginning.

## Dark boundaries

Effects.Committed receives operation, affected IDs and public visibility after
a successful commit. No vector, model, telemetry or persona client is wired.
No durable effect delivery is assumed. Redis invalidation is best effort.
This is an isolated Firestore implementation of the route mutations. It does
not implement Python's historical-store materialization, private encryption,
full canonical commit/outbox and graph machinery, legacy review ledger, legal
hold coordination, parity capture, client device attribution or environment
dependent import blocking. Canonical review correction handles argument changes,
but conflicting facts are not automatically retired. Readback is a projection
of supported fields. Body validation covers the mutation contracts and core
memory fields, with a 4 MiB envelope. Do not mount against production data.

The pinned archcheck treats internal/store as a job family and expects a
singular userdatawrite design directory. The requested layout needs adapter
ownership and design registration resolved before integration. The unit makes
no changes to the checker, registry, binaries or platform.
