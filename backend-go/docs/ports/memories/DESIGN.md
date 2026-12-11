DESIGN: Keep the Memories routes on Python until Go has the corresponding canonical read or apply authority.

Python source: BasedHardware/omi origin/main at `27e89f32a434a2118b38613f0d9fd05562c38cf1`. Integration base: `60954c42d393821a7bf3471965f700ca02a43523`. The memory routers, models, database and service paths were compared across those refs. The router set is mounted by `backend/app_roles.py:218,294-295`. Production flag values and traffic were outside this review.

## Python behaviour being replaced

The first candidate is review-detail, after the canonical review-source decoder is available. Its read has a small fixed fan-out. The list route needs a separate port: its apparent GET-only contract includes repair and persistent cursor movement.

| Route | Python entry point | Boundary |
| --- | --- | --- |
| POST /v1/memories/extract | `backend/routers/memories.py:441` | Generated compute and LLM extraction. Frozen pending traffic evidence. |
| POST /v3/memories | `backend/routers/memories.py:480` | `create_external_memory` owns canonical intake and ledger apply. |
| POST /v3/memories/batch | `backend/routers/memories.py:545` | `create_external_memory_batch` owns canonical batch intake. |
| POST /v3/memories/imports/batch | `backend/routers/memories.py:653` | `ingest_memory_import_batch` owns import admission and receipts. |
| GET /v3/memories | `backend/routers/memories.py:713` | `read_page` / `read` merge canonical and historical views with suppression, exposure policy and signed continuation. |
| GET /v3/memories/ledger-history | `backend/routers/memories.py:894` | `read_ledger_history_page` reads an authoritative history projection and uses its own signed cursor. |
| GET /v3/memories/review-queue | `backend/routers/memories.py:966` | `list_review_conflicts` reprojects candidates against source items, repairs stale queue rows and advances a legacy scan cursor. |
| GET /v3/memories/review-queue/{review_id} | `backend/routers/memories.py:984` | `get_review_conflict` reads the queue row and validates canonical candidate authority against the parsed source item. |
| POST /v3/memories/review-queue/{review_id}/resolve | `backend/routers/memories.py:1001` | `resolve_review_conflict` applies canonical decisions and destructive-gate checks. |
| DELETE /v3/memories/batch | `backend/routers/memories.py:1034` | `delete_batch` handles destructive admission, canonical lineage and historical cleanup. |
| DELETE /v3/memories/{memory_id} | `backend/routers/memories.py:1075` | `delete` handles legal holds and canonical lineage. |
| DELETE /v3/memories | `backend/routers/memories.py:1093` | `delete_default` / `delete_all` own the destructive gate, historical suppression and review privacy cleanup. |
| POST /v3/memories/{memory_id}/review | `backend/routers/memories.py:1116` | `review` resolves canonical authority and can materialize a historical target. |
| POST /v3/memories/{memory_id}/revert | `backend/routers/memories.py:1136` | `revert_superseded_ledger_fact` appends a lineage-aware replacement. |
| PATCH /v3/memories/{memory_id} | `backend/routers/memories.py:1161` | `update_content` corrects a ledger fact or materializes and updates a historical target. |
| PATCH /v3/memories/{memory_id}/visibility | `backend/routers/memories.py:1198` | `update_visibility` owns canonical materialization, suppression, cache invalidation and executor cleanup. |
| PATCH /v3/memories/{memory_id}/read | `backend/routers/memories.py:1243` | `update_read_status` applies canonical product metadata. |
| PATCH /v3/memories/{memory_id}/baseline | `backend/routers/memories.py:1271` | `update_baseline` uses the same canonical product metadata path. |
| GET /memory/search | `backend/routers/memory_product.py:115` | Product authorization and default-visible Firestore projection. |
| GET /memory/vector/search | `backend/routers/memory_product.py:176` | Rollout-bound vector projection, source revalidation and repair outbox. |
| GET /memory/archive/search | `backend/routers/memory_product.py:232` | Explicit archive grant and archive product projection. |
| GET /memory/admin/users/{uid}/non-active-route-report | `backend/routers/memory_admin.py:73` | Admin audit reads a named owner's audit collection. The owner-fenced Go read takes the authenticated tenant. |
| POST /memory/admin/users/{uid}/short-term-lifecycle/run | `backend/routers/memory_admin.py:100` | Lifecycle runner mutates authoritative items and writes transition receipts. Frozen by the brief. |

## Reads and writes

This draft adds zero runtime reads or writes. These are the storage invariants to preserve:

- `users/{uid}/memory_items/{memory_id}` holds identity and owner (`memory_id`, `uid`, `canonical_memory_id`), version and lineage (`version`, `item_revision`, `ledger_commit_id`, `ledger_sequence`, `ledger_schema_version`, `source_commit_id`, `source_commit_sequence`, `account_generation`, `superseded_by`), content and provenance (`content`, `body`, `normalized_content_key`, `content_hash`, `evidence`, `source_state`), exposure (`tier`, `status`, `processing_state`, `visibility`, `sensitivity_labels`, `user_asserted`), timing (`captured_at`, `updated_at`, `expires_at`, `valid_from`, `valid_to`), device evidence and corroboration, graph fields and lifecycle promotion. The authoritative schema and defaults are in `backend/models/product_memory.py:181`. Treat payload and derived fields as owner content. A protected payload must go through its matching Python-compatible codec before projection. Apply, extraction, finalization, imports and the short-term lifecycle share these records.
- `users/{uid}/memory_state/{head,apply_control}` and `memory_commits/{commit_id}` hold authority and commit metadata. The commit row carries owner, account/source generations, sequence, operation ID, item and outbox IDs and update time. Head trust comes from `backend/models/memory_state_head.py:16`. `backend/database/memory_apply_store.py:2652-2708` stages control, head, commit, items, graph assertions, review rows and `memory_outbox/{event_id}` together. Consumers must use the committed operation and its event IDs to correlate work.
- Related owner paths are enumerated by `backend/database/memory_collections.py:15-158`: operations, lineage, evidence, historical overrides, source replacement and reopen receipts, import runs/artifacts/candidates, deletion receipts, review queue, audit outcomes and lifecycle transitions. The serving readers also consult historical rows. Tenant reads and writes in a Go implementation require the account-deletion fence.
- The initial review-detail candidate needs Firestore only. It has no Redis, Postgres, bucket, queue or outbound provider dependency.

## Cost per unit

Python list limits output to 1–500 items, uses a bounded legacy offset window and shares the request budget across keyset traversal and fallback. Read cost depends on rows scanned, source lookups and suppression; a page of 500 emitted items can consume more than 500 reads. The standard list budget has defaults of 24 seconds and 25,000 documents. A future port must preserve honest truncation and suppress the continuation header when truncated. The signed cursor binds owner, scope, archive/pending options and stream keysets (`backend/utils/memory/universal_list_cursor.py:143,177`).

Review-detail needs one review-row read plus at most one source-item read in Python. A Go fenced implementation also reads the owner deletion marker; measure it explicitly in the recorder before claiming cost parity. The current draft adds zero paid calls. Compare `omi_api_request_seconds` by route and the list budget's documents-read and truncation observations before moving traffic.

## Implicit state

- The canonical apply transaction persists the item, commit and outbox event together. Index repair happens after commit and consumes the recorded event.
- Visibility submits historical cleanup after the durable override and the HTTP handler schedules persona postprocessing. Go needs durable handoff before adopting those effects. Python invalidates the prompt cache after mutations. The list response declares `Cache-Control: no-store`.
- Review list sorts by impact, creation time and document ID descending. Rows missing ranking fields require the bounded legacy document-ID scan and its durable cursor. See `backend/database/review_queue.py:550-675`.
- Device scope depends on query selectors and desktop device headers (`backend/routers/memories.py:374-403`). Old documents require model defaults and migration-aware suppression. A missing apply head, ciphertext, or old row cannot be interpreted as a clean canonical result.

## Crash and race table

| Interleaving | Required durable boundary and retry behavior |
| --- | --- |
| Edit against canonical apply | Serialize against the same apply head and item revision. A losing transaction rereads both before constructing a replacement; stale work cannot overwrite the winner. |
| Delete-all against extraction | Preserve destructive admission and use a durable traversal bound plus a completion receipt before claiming whole-scope completion. A scan cannot establish that a producer has settled. Python's multi-phase cleanup stays in service. |
| Partial batch deletion | Keep transaction operations below Firestore's 500-write bound, including side records. A future multi-transaction job needs per-chunk receipts and resumable cleanup. |
| Commit before outbox dispatch | Item and event persist in one transaction. On interruption the worker resumes from the existing event. |
| Revert against another edit | An authoritative lineage and tail revision check belongs in the apply transaction. A stale revert fails or re-evaluates against the new tail. |
| Legal hold arrives during delete | Hold validation and gate ownership must survive the transition from admission to tombstones and cleanup. A retry reacquires or proves its current gate. |
| Account deletion mid-batch | Stop new writes on the transaction fence. A resumed job must revalidate owner authority before each chunk. |
| Create retry | Preserve the canonical operation ID and its committed item IDs. A replay requires a durable operation receipt to return the original result. |
| Review detail against source mutation | Read the row and source through the same owner-fenced snapshot; only project a candidate after the full canonical source validity check. |

## Departures from Python

No runtime departures in this draft. Future cases must cover deletion fencing, durable visibility work and protected-payload refusal before those changes are adopted.

## Decision

Use an owner-fenced port for each authoritative read or apply capability. Direct CRUD against `memory_items` would omit historical suppression, apply receipts or response authorization on the routes above. Start review-detail with a typed canonical source decoder and prove old, missing, stale, malformed and deleting-owner cases before registering it. Keep the pilot as an independent harness fixture.

ETA: 6–10 hours for a review-detail slice with recorder coverage after agreeing on the canonical decoder and fenced-read cost accounting. Ledger writes require a separate canonical apply port estimate.

SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)
