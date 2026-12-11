DESIGN: Port the remaining 22 Memories routes in three slices. 2a covers the signed-cursor canonical reads, 2b the review reads that write side effects plus the operator report, and 2c the canonical apply and destructive set behind one apply port. Three routes stay on Python.

This dossier is design only: it adds no Go or Python code and no runtime reads or writes. Slice 1 (`GET /v3/memories/review-queue/{review_id}`) is covered by [DESIGN.md](DESIGN.md) and [ORACLE.md](ORACLE.md). `backend/routers/knowledge_graph.py` (5 routes) is outside this unit.

Python source: BasedHardware/omi `origin/main` at `dd00a6c55f0f346bbf5455b04c7219b6acee01a6`. The routers, `backend/utils/memory/`, `backend/database/{review_queue,memory_apply_store,memory_imports,legal_holds}.py`, `backend/utils/other/list_budget.py`, `backend/utils/client_device.py`, `backend/models/` and `backend/utils/rate_limit_config.py` are byte-identical to the Slice 1 pin `27e89f32a434`, so every line reference in DESIGN.md still applies. Production flag values, traffic and data were not read.

## Route breakdown

| Slice | Route | Python entry point | Rate limit (`rate_limit_config.py:212-245`) | Gate |
| --- | --- | --- | --- | --- |
| 2a | GET /v3/memories | `routers/memories.py:713` → `MemoryService.read_page` / `read` | none | capture plus first-party Sonnet review |
| 2a | GET /v3/memories/ledger-history | `routers/memories.py:894` → `read_ledger_history_page` (`memory_service.py:3648`) | none | same |
| 2a | GET /memory/search | `routers/memory_product.py:115` → `default_product_search` (`memory_service.py:3828`) | none | same |
| 2a | GET /memory/archive/search | `routers/memory_product.py:232` → `fetch_archive_product_memory_search` | none | same |
| 2b | GET /v3/memories/review-queue | `routers/memories.py:966` → `review_queue.list_review_conflicts` (`review_queue.py:550`) | `memories:review` 120/h | same |
| 2b | GET /memory/admin/users/{uid}/non-active-route-report | `routers/memory_admin.py:73` → `fetch_non_active_route_audit_report` | none | same, plus operator target fence |
| 2b′ | PATCH /v3/memories/{id}/read | `routers/memories.py:1243` → `update_product_fields` (`memory_service.py:4268`) | `memories:modify` 120/h | waits for the 2c apply port |
| 2b′ | PATCH /v3/memories/{id}/baseline | `routers/memories.py:1271` → `update_product_fields` | `memories:modify` 120/h | waits for the 2c apply port |
| 2c | POST /v3/memories | `routers/memories.py:480` → `create_external_memory` | `memories:create` 60/h | Opus review |
| 2c | POST /v3/memories/batch | `routers/memories.py:545` → `create_external_memory_batch` | `memories:batch` 30/h | Opus |
| 2c | POST /v3/memory-imports/batch | `routers/memories.py:653` → `ingest_memory_import_batch` (`memory_imports.py:90`) | `memory_imports:batch` 60/h | Opus |
| 2c | PATCH /v3/memories/{id} | `routers/memories.py:1161` → `update_content` (`memory_service.py:4211`) | `memories:modify` 120/h | Opus |
| 2c | PATCH /v3/memories/{id}/visibility | `routers/memories.py:1198` → `update_visibility` (`memory_service.py:4245`) | `memories:modify` 120/h | Opus |
| 2c | POST /v3/memories/{id}/review | `routers/memories.py:1116` → `review` (`memory_service.py:4260`) | `memories:modify` 120/h | Opus |
| 2c | POST /v3/memories/{id}/revert | `routers/memories.py:1136` → `revert_superseded_ledger_fact` (`memory_service.py:2399`) | `memories:modify` 120/h | Opus |
| 2c | POST /v3/memories/review-queue/{id}/resolve | `routers/memories.py:1001` → `resolve_review_conflict` (`review_queue.py:826`) | `memories:review` 120/h | Opus |
| 2c | DELETE /v3/memories/{id} | `routers/memories.py:1075` → `delete` (`memory_service.py:4315`) | `memories:delete` 60/h | Opus |
| 2c | DELETE /v3/memories/batch | `routers/memories.py:1034` → `delete_batch` (`memory_service.py:4421`) | `memories:delete_batch` 10/h | Opus |
| 2c | DELETE /v3/memories | `routers/memories.py:1093` → `delete_all` / `delete_default` (`memory_service.py:4547,4584`) | `memories:delete_all` 2/h | Opus |
| Python | POST /v1/memories/extract | `routers/memories.py:441` | `memories:extract` 30/h | frozen: LLM and generated compute |
| Python | GET /memory/vector/search | `routers/memory_product.py:176` | none | frozen: vector rollout and repair-purge outbox writer |
| Python | POST /memory/admin/users/{uid}/short-term-lifecycle/run | `routers/memory_admin.py:100` | none | frozen by the brief: lifecycle mutation runner |

**PATCH read and baseline move to 2b′.** The brief listed them under 2b, but neither is a read. Each goes through `MemoryService.update_product_fields` (`memory_service.py:4268-4293`), which does four things:

- checks the deployment write fence (`ensure_canonical_mutation_ready`, `:2015`);
- can turn a historical row into a canonical item (`_ensure_canonical_target` → `_materialize_legacy`, `:4140-4194`), which means one canonical apply plus one historical override;
- patches canonical product metadata;
- after the commit, cleans up the historical row physically and clears the prompt cache.

These routes therefore need the canonical apply port that 2c builds. They are its smallest users, so they should land first on that port, before the destructive routes. Keeping them in 2b would have meant either a second write path or answering historical targets differently from Python.

Each Go route keeps the Python auth set `{AuthFirebaseUser, AuthAdminKeyUID}` with `Deletion: GateEnforced`, `Surface: SurfaceFirstPartyApp` and `DataDomain: DomainMemories`, like Slice 1. The operator report is the one exception; see 2b.

## Slice 2a: canonical reads

All four routes are read-only and run in one `docstore.FencedRead` per Firestore round trip group, keyed to the authenticated tenant. Every response carries `Cache-Control: no-store`.

### GET /v3/memories

**Request.**

- `limit`: clamped to 1–500 (`memories.py:752`).
- `offset`: `max(0, offset)`.
- `cursor`: trimmed; an empty value means the first page (`:189-195`).
- `include_archive`: bool.
- `device_scope`: `all`, `current` or `explicit`, trimmed and lower-cased (`client_device.py:50-54`).
- `client_device_id`.
- `view` and `as_of`: accepted for wire compatibility. The served view is always `released`.
- Headers `X-App-Platform` and `X-Device-Id-Hash`.

**Device scope.**

- `current` derives `client_device_id` as `<platform>_<hash8>`. The platform must be one of `android ios linux macos web windows` and the hash must match `[0-9a-f]{8}` (`client_device.py:65-72`). Anything else gives no ID.
- A scoped request with no ID answers `400` with these exact strings (`device_scope_filter.py:31-39`):
  - `device_scope=current requires X-App-Platform and X-Device-Id-Hash headers`
  - `device_scope=explicit requires client_device_id query parameter`
- An unknown scope answers `400 device_scope must be one of: all, current, explicit`.

**Response headers, always set.**

- `X-Omi-Memory-Device-Scope-Supported: true`
- `X-Omi-Memory-Canonical-Lifecycle-Exposed: true`
- `X-Omi-Memory-Default-Delete-Supported: true`
- `Cache-Control: no-store`

**Response headers, conditional** (`_finalize`, `memories.py:768-778`).

- `X-Omi-Memory-Next-Cursor`: only when a cursor exists and the page is not truncated.
- `X-Omi-List-Truncated: true`: when the request budget or the page reports truncation.

These rules never send a cursor on a truncated page.

**Control flow.** The order must match `memories.py:796-891`:

1. A non-empty cursor with the `memory_list_index_window` lever on for this uid goes to `read_page`. A `400 invalid_or_stale_cursor:*` there falls back to first-page or offset mode, without the cursor. A non-zero offset alongside a valid cursor is `400 Memory cursor pagination cannot be combined with offset`.
2. With the lever off, a cursor plus an offset is `400`, and a cursor alone goes to `read_page`. Its cursor errors propagate.
3. With no cursor and offset 0, `read_page(cursor=None)` runs. Scan-budget exhaustion (`MEMORY_LIST_SCAN_BUDGET_DETAIL`) returns `[]` truncated with no fallback. Any other `MemoryBackingStoreUnavailable`, such as a missing cursor secret, falls back to the offset reader on the **same** budget.
4. Otherwise the offset reader runs, bounded by `MAX_COMPATIBILITY_WINDOW = 5000` (`memory_service.py:831`).

**Lever.** Go reads `FIRESTORE_READ_LEVERS` and computes the same per-uid bucket as `config/firestore_read_levers.py` (`cohort_bucket("memory_list_index_window:<uid>")`). The lever also selects the sort key (`window_sort_key`) and `validate_window_cursors`. The bucket function is a parity fixture of its own; see [requests/list-cursor-codec.md](requests/list-cursor-codec.md).

**Merge.** The merge keeps three keyset streams:

- canonical;
- historical with `updated_at` present;
- historical with only `created_at`.

Each stream has an emitted position and a raw scan position. A row suppressed by canonical identity or canonical state advances its stream without being emitted. A historical row is suppressed when one of these exists: a canonical item with the same ID, a `memory_historical_overrides/{id}` row, or a tombstone status. Old documents decode with the `MemoryDB` model defaults; a row that fails to decode is skipped and counted, never emitted. The cursor is minted only when the page is not truncated (`memory_service.py:3437-3472`).

**Signed cursor.** The `uml` v3 cursor must be byte-identical, so Go can continue a cursor that Python minted and the reverse. The full codec spec is in [requests/list-cursor-codec.md](requests/list-cursor-codec.md). In short:

- the token is `uml.<b64url(canonical_json(payload))>.<b64url(HMAC-SHA256(secret, payload_segment))>` with `=` padding stripped;
- `canonical_json` is Python `json.dumps(sort_keys=True, separators=(',',':'))`, which escapes non-ASCII as `\uXXXX`;
- the secret is `MEMORY_V3_CURSOR_SECRET` and the TTL is `MEMORY_V3_CURSOR_TTL_SECONDS` (default 86,400 s, minimum 1).

### GET /v3/memories/ledger-history

- `limit` is clamped to 1–500.
- The `offset + limit` window may not exceed 5000. A larger window is `413 Ledger history pagination window exceeded` (`memory_service.py:3672-3676`).
- The provider reads newest first by `(updated_at, memory_id)`, with a window of 500 rows plus 1 sentinel row.
- A row is emitted only when `is_ledger_history_item` accepts it: rejected, closed, or `legacy_migration` provenance. Tombstoned and hidden rows never appear.

**Cursor.** The `umh` v1 cursor format is `umh.<b64url(canonical_json({v,uid,updated_at,memory_id,expires_at}))>.<sig>`. It shares the secret and TTL with `uml`.

- With a cursor present, the offset is forced to 0.
- Decode errors are `400 invalid_or_stale_cursor:{missing_secret|malformed_cursor|invalid_signature}` (`memories.py:228-282`).
- A missing secret on encode silently drops the next cursor but keeps the truncation header (`:201-225`).
- The continuation key is the last scanned row before the sentinel. When `limit` ends the page inside the window, the key is the last returned row (`memory_service.py:3700-3716`).

**Errors.** `ListReadBudgetExhausted` and every other failure map to `503 Ledger history unavailable`. Headers: `Cache-Control: no-store`, plus `X-Omi-Memory-Next-Cursor` and `X-Omi-List-Truncated` under the same rules as above.

### GET /memory/search

**Request.**

- `query`.
- `limit`: 1–500; otherwise `400 limit must be between 1 and 500`.
- `offset`: ≥0; otherwise `400 offset must be non-negative`.
- `view`: ignored.
- `as_of`: must be timezone-aware when present (`400 as_of must be timezone-aware`). It is then ignored, because `view='released'` is forced (`memory_product.py:115-173`).

**Budget.** One list budget, `route='/memory/search'`, of min(24 s, resolved budget) and 25,000 documents. It covers both the authorization reads and the search. Exhaustion is `503 memory_search_busy` with `Retry-After: 1`.

**Authorization.**

- `authorize_memory_product_memory_route` reads the global read gate and the default rollout for `consumer=omi_chat`, `surface=product_default_search` (`product_authorization.py:462`).
- A denial answers `decision.status_code` with the observability map as `detail`.

**Response.** The service body, plus `policy`, `global_read_gate`, `rollout` and `archive_default_visible: false`. A `ValueError` is sanitized to `400 Invalid {limit|offset|as_of} parameter` or `400 Invalid search parameters`.

### GET /memory/archive/search

- The same `limit` and `offset` validation applies.
- `include_archive=false` is `403 explicit archive capability is required`.
- Authorization adds `explicit_archive_request` and `requires_archive_capability`, which reads the archive rollout.
- The response adds `archive_capability_required: true` and `archive_capability_granted`.

**Go bounds.** Go runs the item read under the unit's list budget (24 s, 25,000 documents) with the `503 memory_search_busy` contract. The archive filter is `query_archive_product_memory_items` with `now = as_of or now`.

This slice registers only after the recorder has measured the read count on the corpus accounts and the Go budget has been set to cover them. See the cost table.

### 2a shared requirements

- One decoder for canonical `MemoryItem` and historical `MemoryDB`, shared with Slice 1's `decodeReviewSource`. A protected payload whose codec Go does not implement fails closed with `503`; it is never projected raw.
- Response serialization goes through one Go equivalent of `memory_list_response` / `memory_item_response` with `MemoryApiExposure.CANONICAL`. The field set and `null` handling come from a golden file captured off the recorder.
- `budget.observe` outcomes (`complete`, `truncated`, `exhausted`) become `omi_list_read_*` metrics with the same route labels: `memories`, `memories-ledger-history` and `/memory/search`.

## Slice 2b: review reads with write side effects, and the operator report

### GET /v3/memories/review-queue

**This GET writes.** The Go port must perform the same writes and fence them, or it will diverge from Python on the very next call.

**Request.**

- `status` defaults to `pending`.
- `limit` must be 1–500. FastAPI rejects anything else with `422`.

**Ranked lane** (`review_queue.py:550-620`). The order is `impact` DESC, `created_at` DESC, `__name__` DESC, read in pages of `min(limit, 100)`. The lane reads up to `ceil(limit/100) + 2` pages.

- Each page batch-reads its canonical source items once (`_authoritative_canonical_review_page`, `:407-440`).
- Each item is projected with Slice 1's authority check.
- Items are deduplicated by `review_id`.

**Repair, ranked lane** (only when `status` is non-empty). A canonical row that is pending but whose source is missing, invalid or stale is rewritten with the redaction fields at `:443-464`: `status: tombstoned`, `previous_status`, `reason`, a redacted `candidate`, `permitted_uses: []`, `resolved_at` and `updated_at`.

- The rewrite carries a compare-and-set precondition on the row's `update_time` from the read (`LastUpdateOption`).
- `update`, never `set`: it cannot create a missing row.

**Legacy lane** (`:620-668`). This lane exists for rows missing `impact` or `created_at`. It reads up to 100 rows by `__name__` DESC, starting after the durable cursor at `users/{uid}/<review_queue_state>/review_queue_legacy_scan_<sha256(status)[:16]>`.

- The cursor payload is `{schema_version: 'memory_review_legacy_scan_cursor.v1', uid, status, last_review_id, updated_at}`. A malformed cursor document is deleted.
- Rows that already carry both rank fields are skipped. The rest are projected and repaired, with `impact: 0.0` and `created_at: datetime.min UTC` backfilled.
- The cursor is then advanced: `set` when 100 rows were read, `delete` when the scan reached the tail.

**Result.** The two lanes are merged, sorted by `(impact, created_at, review_id)` DESC, and cut to `limit`.

**Go port.**

- The read phase uses one `FencedRead`.
- Each repair write and the cursor `set`/`delete` run in a `docstore.Fenced` transaction keyed to the tenant. The row's `update_time` from the read phase is re-checked inside that transaction, so a concurrent resolve wins.
- The cursor write rereads the cursor document in the same transaction and writes only when `last_review_id` is unchanged.
- Repairs are idempotent: replaying one produces the same document.
- Read cost: the ranked pages, plus one source `GetAll` per page, plus up to 100 legacy rows, plus their sources, plus 1 cursor read, plus the deletion marker. The write count equals the stale rows plus at most one cursor write. Both are recorded per case.

### GET /memory/admin/users/{uid}/non-active-route-report

**Auth.** `AuthAdminKey` through the `secret-key` header, as a service principal, with `Surface: SurfaceAdmin`. Python's `has_valid_admin_key` (`utils/admin_key.py`) compares in constant time and refuses an empty key. The Go shell's admin authenticator already matches that.

**Validation order.** The shell authenticates before validating anything, so a request without a valid key is `403` whatever its query.

**Target.** The path `{uid}` is the **target**, not the principal's tenant. The shell's `GateEnforced` keys on the principal's tenant and so does not fence a target.

The adapter therefore runs `FencedRead` with an operator `TargetState`: a `docstore.Live` whose `Tenant()` is the validated path uid. The fence reads the **target's** deletion marker and refuses with the shell's gate reply if the target is being deleted. The new primitive is specified in [requests/operator-target-fence.md](requests/operator-target-fence.md). A path uid that is not a valid Firestore document ID is `400` before any read.

**Read.** `users/{uid}/non_active_memory_routes`, optionally filtered by `run_id` equality (`non_active_route_audit.py:171-176`). The scan has a list budget and a document cap. A truncated report is refused with `503`, never returned partial, because the report is a no-silent-loss audit.

- `expected_source_ids` is split on commas, trimmed, and empty values are dropped (`memory_admin.py:23-27`).
- The report is built by a Go port of `build_non_active_route_audit_report`, with the JSON shape pinned by golden file.

**Operator attribution.** Each call writes a structured log line with the operator class, a hash of the target uid, `run_id` present or absent, rows scanned and outcome. The line carries no content.

## Slice 2c: canonical apply, ledger writes and destructive gates (Opus-gated)

2c rests on one Go **canonical apply port**, specified in [requests/canonical-apply-port.md](requests/canonical-apply-port.md). No 2c route writes `memory_items` any other way. 2b′ uses the same port.

The port follows the `memory_apply_store.py` contract:

1. One Firestore transaction reads the owner deletion marker, `memory_state/apply_control` and `memory_state/head`, then each target `memory_items/{id}` and its expected `item_revision`.
2. It refuses with the intake-paused error unless `MemoryRolloutMode` is `write` or `read` (`memory_apply_store.py:98-106`).
3. It stages the new item revision, the head (`ledger_sequence + 1`, `ledger_commit_id`), `memory_commits/{commit_id}`, the graph assertions and review rows, and `memory_outbox/{event_id}`, all in the same commit (`memory_apply_store.py:2652-2708`).
4. The operation ID is the idempotency key: a replay with the same operation ID returns the committed result.

Losing a transaction race reruns the whole read set; nothing built from stale reads is committed.

**Per route.**

- **POST /v3/memories** (60/h) and **POST /v3/memories/batch** (≤100 items, 30/h).
  - The import guard (`_guard_import_memory_write`) behaves per `import_write_block_mode`. `enforce` answers `409 {error: import_must_use_evidence_ingress, use_endpoint: /v3/memory-imports/batch}`.
  - Per-file local import tags are acknowledged and dropped without persisting.
  - `MemoryDB.from_memory` builds the item with `manually_added = category == manual`. When manual, `source_type`, `source_signal` and `extractor_id` are `manual` / `manual` / `manual_memory_submission`; otherwise `api` / `api` / `external_memory_submission`. `client_device_id` comes from the device headers.
  - The apply uses `require_canonical_promotion=True` and does not upsert vectors.
  - A batch with any public item submits the persona update **after** commit.
  - Unexpected errors are `503 Service temporarily unavailable`.
- **POST /v3/memory-imports/batch.**
  - `ingest_memory_import_batch` stores evidence artifacts, import runs and candidates, with receipts. It does not create memories.
  - A missing Firestore client, or any failure, is `503`.
- **PATCH /v3/memories/{id}** (body `{value}` with `extra: forbid`; the deprecated `?value=` is still accepted; neither present is `422 Missing memory mutation value`).
  - A `knowledge_ledger.v1` item is corrected by appending a replacement through `_correct_ledger_fact` (`memory_service.py:2176`), and the response carries `memory`.
  - Otherwise the target is materialized and its content updated, and the response is `{status: ok}` only.
  - `ValueError` maps to `404`. A locked item is `402`.
- **PATCH /v3/memories/{id}/visibility.**
  - `value` must be `public` or `private`; otherwise `400 Invalid visibility value`.
  - The write runs under the visibility mutation budget. Exhausting it is `409` or `503` with `Retry-After` (`visibility_retry_http_exception`).
  - Historical cleanup and the persona update run after commit; see durable handoff below.
- **POST /v3/memories/{id}/review** (`?value=bool`): validate the target, then `review`, then record memory feedback after commit.
- **POST /v3/memories/{id}/revert** (`{operation_id: uuid}`, `extra: forbid`).
  - Lineage-aware append, with the chain length capped by `MAX_LEDGER_REVERT_CHAIN_LENGTH = 64`.
  - A retry with the same operation ID returns the original append.
  - `Cache-Control: no-store`.
- **POST /v3/memories/review-queue/{id}/resolve.**
  - `decision` must be one of `accept reject correct timeout`; otherwise `400 Invalid review decision`.
  - `timeout` becomes `accept` or `drop` by the veracity band.
  - **Go ports only rows with `authority == "canonical_memory"`** (`resolve_canonical_memory_review`). A request for any other row answers through a typed delegation outcome, and the captain routes it to Python until the legacy queue drains. This keeps one review authority per row.
  - `reject` and `drop` take the destructive gate.
  - Gate takeover, an operation in progress, or the legal-hold authority being unavailable all answer the account-gate busy response.
  - A missing row is `404 Review item not found`. A stale or already-resolved row answers `200` with `status: stale_review` or `already_resolved`.
- **DELETE /v3/memories/{id}**, **DELETE /v3/memories/batch** (≤100 IDs, deduplicated, all-or-nothing validation) and **DELETE /v3/memories?scope=all|default.**
  - Each holds the `explicit_memory_deletion` destructive gate for the whole operation (`_legal_hold_gated_deletion`, `memory_service.py:190-215`).
  - Each writes the historical tombstone override **before** the canonical tombstone, then purges canonical projections, then purges review-queue privacy, then cleans up historical rows, then deletes the override, then clears the prompt cache.
  - `402` for locked items, `404` for unknown IDs, `413` for a batch over the transaction limit.
  - Go keeps Python's exact `scope=default` semantics, including which historical rows it cleans up. A recorder case pins them.

**Go rules for every 2c route.**

1. **Fence and gate in the transaction.** Every override, tombstone, purge and cleanup chunk is a `docstore.Fenced` transaction. It reads the deletion marker **and** the destructive-gate token in the transaction and refuses if either has moved.
2. **Chunking.** Each transaction stays under 500 writes, side records included. Whole-scope deletes (`DELETE /v3/memories`) run as a resumable job with a durable traversal bound and per-chunk receipts. The handler returns only after the completion receipt exists. A partial attempt can be resumed by the same gate holder or reacquired.
3. **Durable post-commit effects.** Historical cleanup, the persona update, the memory-feedback record and prompt-cache invalidation are each an outbox row committed in the apply transaction and consumed by a worker.
   - The HTTP response never waits on them, except for deletion privacy cleanup, which completes inside the request.
   - Prompt-cache invalidation also runs synchronously after commit; its outbox row is the retry.
4. **Bounded bodies.** `correction` on resolve and `arg_changes` inside it are capped at the request body limit and at `MAX_MEMORY_ARGUMENTS_JSON_BYTES` of canonical JSON before the transaction starts. Oversized input is `422`. Go stores `target_fact_id` only as audit, exactly as `resolve_canonical_memory_review` does (`canonical_memory_adapter.py:3380-3382`).
5. **Write fence.** Every 2c route except the privacy deletes enforces the deployment `MemoryRolloutMode` both at the handler (`ensure_canonical_mutation_ready`) and in the apply port. Deletes stay available while intake is paused, as in Python.

## Stays on Python

| Route | Why it stays |
| --- | --- |
| POST /v1/memories/extract | Generated-compute gate plus an LLM call through `utils.llm.memories`. Frozen until traffic evidence and an LLM gateway port exist. |
| GET /memory/vector/search | Needs Pinecone candidates, hydration against `vector_projection_commit_id` and `account_generation`, and the vector repair-purge outbox writer. Waits for the vector rollout. |
| POST /memory/admin/users/{uid}/short-term-lifecycle/run | Mutates authoritative Short-term items and writes transition receipts (`jobs/short_term_lifecycle_worker.py`). Frozen by the brief; it belongs with the lifecycle job port, not an HTTP slice. |

## Cost per unit

Reads are Firestore document reads; every Go row adds the owner deletion marker, which was counted in Slice 1. Every slice adds no paid provider calls.

| Route | Python per request | Go target | Measure before traffic |
| --- | --- | --- | --- |
| GET /v3/memories | rows scanned across 3 streams + suppression lookups, ≤ 25,000 docs / 24 s budget; first-page fallback shares the budget | identical scan bound; +1 marker | `omi_list_read_documents_total{route="memories"}`, truncation ratio |
| GET /v3/memories/ledger-history | ≤ 501 provider rows | ≤ 501 + 1 marker | same, `route="memories-ledger-history"` |
| GET /memory/search | authz (global gate + rollout) + service scan under the shared budget | identical + 1 marker | same, `route="/memory/search"` |
| GET /memory/archive/search | authz + archive rollout + item read (recorder measures) | list budget, 25,000-doc cap | recorder counts per corpus account |
| GET /v3/memories/review-queue | ≤ (⌈limit/100⌉+2)·100 rows + 1 `GetAll` per page + ≤ 100 legacy rows + sources + 1 cursor read; writes = stale rows + ≤ 1 cursor | identical reads + marker per transaction; same writes | recorder read and write counts |
| GET non-active-route-report | recorder measures | list budget and document cap over `non_active_memory_routes` (optionally by `run_id`); a scan that would truncate answers `503` | recorder counts |
| PATCH read / baseline | 1 fetch + apply txn (control, head, item) + optional materialization | 1 apply txn + marker | apply commits per request |
| 2c creates | 1 apply txn per item batch; batch ≤ 100 | same | `memory_outbox` rows per commit |
| 2c deletes | gate acquire + overrides + tombstone txn + purges + cleanup | chunked fenced txns ≤ 500 writes | writes per deleted ID |

Do not move traffic before comparing `omi_api_request_seconds` by route on each runtime.

## Implicit state

- **Cursor secret and TTL** are process environment shared by Python and Go (`MEMORY_V3_CURSOR_SECRET`, `MEMORY_V3_CURSOR_TTL_SECONDS`). Rotating the secret invalidates every outstanding `uml`/`umh` cursor on both runtimes at once. Clients fall back to the first page via `400 invalid_or_stale_cursor:invalid_signature`.
- **Per-uid lever bucket.** `FIRESTORE_READ_LEVERS` decides `memory_list_index_window` per uid. A cursor minted under one lever state and presented under the other is either validated or rejected by `validate_window_cursors`; both runtimes must agree on the bucket.
- **Legacy review scan cursor.** The durable document `review_queue_legacy_scan_<digest>` advances on every pending-queue GET. Two concurrent GETs race on it. Go advances it with a transactional compare-and-set on `last_review_id`: one writer advances it, the other leaves it unchanged, and the scan wraps around.
- **Historical overrides.** `memory_historical_overrides/{id}` is the suppression authority for historical rows. Reads treat its presence as hidden. Deletes write it first and remove it last.
- **Destructive gate token** (`legal_holds.destructive_operation_gate`, `:697`). One gate per account, of kind `explicit_memory_deletion`. Long operations prove ownership again before each phase (`assert_destructive_gate_still_ours`, `:455`).
- **Prompt cache and rejected-feedback cache** (`MemoryService._invalidate_prompt_cache`). Cleared after every mutation; the port clears the prompt cache the chat path reads (owner to confirm).
- **Write fence mode** (`MemoryRolloutMode`). Deployment environment, read on every mutation.
- **Model defaults.** Old `memory_items` and historical rows rely on Pydantic defaults (`models/product_memory.py:181`, `models/memories.py`). Go decoders must apply the same defaults, field by field, from a golden file.

## Crash and race table

| Interleaving | Durable boundary | Go behaviour on retry |
| --- | --- | --- |
| A list page is served while canonical apply commits | Keyset positions are exact microseconds plus document ID | The next page continues after the last emitted keyset. A row committed above the cursor is not seen on this traversal, the same as Python. |
| The cursor secret rotates mid-traversal | none: the cursor is stateless | `400 invalid_or_stale_cursor:invalid_signature`, then the client restarts from page 1 |
| The budget is exhausted mid-merge | none | Honest prefix with `X-Omi-List-Truncated: true` and no cursor. A retry starts over. |
| A review-queue GET repairs a row while resolve commits | The row's `update_time` precondition | The repair loses (precondition failed), is skipped, and the response still projects the row as tombstoned |
| Two review-queue GETs advance the legacy cursor | Cursor document compare-and-set | One wins; the other leaves the cursor alone. Rows are repaired idempotently. |
| Account deletion starts during a review-queue GET | Marker read in every fenced transaction | Remaining writes refuse with `ErrOwnerDeleting` |
| The operator report targets an account being deleted | Target marker in `FencedRead` | Refused with the gate reply |
| Create retried after a commit whose response was lost | Operation ID → commit receipt | The replay returns the committed items and writes nothing new |
| An edit races another edit on the same item | `item_revision` + head `ledger_sequence` in one transaction | The loser rereads and rebuilds, or answers `409` after the attempt cap; it never overwrites the winner |
| A revert races an edit | Lineage tail revision is checked in the apply transaction | A stale revert re-evaluates against the new tail. The same operation ID returns the original append. |
| Visibility commits, then the process dies before cleanup or the persona update | Outbox rows in the apply commit | A worker replays cleanup and the persona update from the outbox |
| Batch delete passes validation, then an item changes before the tombstone | Tombstone transaction rereads each item | `404 Memory not found` with nothing tombstoned (all-or-nothing) |
| A legal hold arrives during `DELETE /v3/memories` | Gate token read in each chunk transaction | The chunk refuses and the request answers account-gate busy. The completed chunks' receipts let the gate holder resume. |
| The process dies mid delete-all | Per-chunk receipts + override-first ordering | Historical rows stay suppressed by their overrides; the retry resumes from the last receipt |
| A canonical review resolve races explicit deletion | Destructive gate for reject/drop; review row read in the apply transaction | Deletion wins and resolve answers `404` or `stale_review`. Accepted content is never re-created after the scrub. |

## Recorder-visible behaviour

Go's design has these recorder-visible behaviours:

- (a) The admin non-active-route report refuses a request whose target account is being deleted, through the operator `TargetState` fence.
- (b) The admin non-active-route report answers `503` when its read budget would truncate the scan.
- (c) `DELETE /v3/memories` answers `account_gate_busy` on timeout and leaves a resumable job.
- (d) A protected payload without an implemented codec fails closed with `503`.

Recorder-visible differences: see requests/*, captain decision pending.

## Decision and estimates

Port 2a first, behind a byte-exact cursor codec with cross-runtime golden vectors. Then 2b, with the fenced side-effect writes and the operator target fence. 2c follows only after the canonical apply port has its own design review (Opus) and an emulator recorder for every row of the crash table. 2b′ is the first user of that port.

| Work | Hours | Depends on |
| --- | ---: | --- |
| `uml`/`umh` codec, lever bucket, golden vectors | 5–8 | – |
| 2a: four routes, decoders, budget, recorder corpus | 16–24 | codec |
| Operator target fence primitive | 3–5 | – |
| 2b: review-queue list with fenced repair, operator report | 10–14 | Slice 1 decoder, fence primitive |
| Canonical apply port (head, revision, commit, outbox, idempotency) | 24–36 | Opus design review |
| 2b′: read and baseline | 4–6 | apply port |
| 2c creates and import | 12–18 | apply port |
| 2c edit, visibility, review, revert, canonical resolve | 16–24 | apply port, outbox workers |
| 2c deletes with gate, chunk receipts and resumable job | 20–30 | apply port, gate port |

SECURITY-FINDING: count=8 (redacted — see private tracker SCA-8351)
