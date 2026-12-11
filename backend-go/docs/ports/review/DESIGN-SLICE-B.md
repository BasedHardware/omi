# Review Slices A2 and B: design dossier

**Rev 2 (2026-12-11).** Public-doc hygiene: three passages are cut to their bare citation or moved to SCA-8351. Contract fixes: exact-restore citation; MM finish is not transactional in Python, so Go's compare there is a departure; marker atomicity split between G, H and T and the reserve-time marker of M and MM; row T's marker has no `created_at`; the correction's in-transaction resolve is a departure; entity-page offers store a v1 item; Spaces admission order, `ensure_ascii` and the three missing rate buckets; fenced reads and fenced offers are approved departures; new mixed-version rows for entity-page and `/v2` alternation and deletion mid-GET.

This is a design only. It adds no Go handlers, and every route here keeps serving from Python until the gates below are answered.

- Python oracle: `origin/main` at `eac3c43b5b1de4b8f2b3f047804f960d047016b7`. Every cited file is byte-identical to the Slice A oracle `a09850cd62db753029556299a53e7c46a9582b2a`, so Slice A's line references still hold.
- Go base: `lane/gp-32-review-entities` at `b94a839c329479cd7d1e8e0bf37478a9d249c3c8` (Slice A: 32/32 parity, 85% mutation).
- Parent design: [DESIGN.md](DESIGN.md). This file replaces its Slice A "Python pending" rows and its undo, redo and correction bullets. Item answers, open-loop answers and Spaces mutations stay as `DESIGN.md` describes and are out of scope here.
- `SECURITY-FINDING: count=6 (redacted — see private tracker SCA-8351)`
- A route marked † below has a held decision in SCA-8351. Do not implement it until the tracker answers.

Python paths are relative to `backend/`. Line ranges are inclusive.

## 1. Route inventory

| # | Method and path | Router | Core logic | Slice | Side effect |
| --- | --- | --- | --- | --- | --- |
| 1 | `GET /v1/review/items` † | `routers/review.py:73–75` | `utils/review.py:147–210`, `database/review_store.py:216–250` | A2 | One offer-receipt upsert for each eligible source |
| 2 | `GET /v2/review/items` † | `routers/review.py:85–87` | same, `include_agent_proposals=True` (`utils/review.py:188–210`) | A2 | Same, including agent proposals |
| 3 | `GET /v1/review/changes` | `routers/review.py:173–175` | `database/review_changes.py:512–571` | A2 | None |
| 4 | `GET /v1/entities/{entity_id}/page` † | `routers/review.py:193–195` | `utils/entity_pages.py:36–80,100–236,273–383` | A2 | At most one offer-receipt upsert succeeds (`:357–367`) |
| 5 | `GET /v1/conversations/{conversation_id}/entities` † | `routers/review.py:204–206` | `utils/entity_pages.py:239–270` | A2 | None |
| 6 | `GET /v1/spaces/{sid}/changes` | `routers/spaces.py:177–193` | `database/cells/feed.py:68–146` | A2 | None. Read-only repeatable-read SQL transaction |
| 7 | `GET /v1/spaces/{sid}/snapshot` † | `routers/spaces.py:130–174,196–215` | `database/cells/feed.py:148–213` | A2 | Admission counter only |
| 8 | `POST /v1/spaces/{sid}/cursors` † | `routers/spaces.py:254–275` | `database/cells/feed.py:75–89,215–233`, `database/cells/purge.py:13–16` | A2 | Monotonic `sync_cursors` upsert |
| 9 | `POST /v1/review/changes/{change_id}/undo` † | `routers/review.py:178–180` | `database/review_changes.py:319–502` and four special paths (§4.2) | B | Ledger commit, target rows, journal, suppression marker |
| 10 | `POST /v1/review/changes/{change_id}/redo` † | `routers/review.py:183–185` | same, `undone=False` | B | Ledger commit, target rows, journal |
| 11 | `POST /v1/entities/{entity_id}/corrections` | `routers/review.py:198–201` | `utils/entity_pages.py:397–423`, `utils/memory/knowledge_ledger.py:286–321` | B | One canonical knowledge-ledger append |

Shared admission:

- The Review routes (1–5, 9–11) answer 404 `review_surface_disabled` before any other check when `REVIEW_SURFACE_MODE` is not `on` (`routers/review.py:44–49`). Reads use the `review:read` rate bucket and writes use `review:write` (`:50–51`).
- Store errors map as follows (`routers/review.py:54–70`): not found gives 404, conflict, stale or validation errors give 409, and an account-gate error gives the retryable 503.
- The Spaces routes (6–8) answer 503 `spaces_sync_api_disabled` before the body is parsed (`routers/spaces.py:40–58`). The route's auth and rate-limit dependency runs next. For the snapshot (7), that dependency also decodes and verifies the page token: a bad token answers 422 and charges `spaces:snapshot` (`:161–174`). Only then does `_serving_space` run (`:65–90`): it checks the ID shape, requires `sid == uid`, requires directory routing to be active, and requires an active owner on a `cell1` space. A bad token on a space the caller does not own therefore answers 422, not 404, and Go keeps that order. Cell errors map at `:93–127`.
- Spaces rate buckets: `spaces:changes` for route 6 (`:182`); `spaces:snapshot` for a first snapshot page and for every invalid token, and `spaces:snapshot_page` for a later page with a valid token (`:171–173`); `spaces:cursors` for route 8 (`:258`).

## 2. Slice A2: read routes

### 2.1 Offer receipts are writes on GET

An offer receipt is the only state that links a GET to an answer. The Python answer path (`review_store.begin_answer`, `:253–283`) refuses any item without a receipt, and it later reads `item`, `source` and `version` back from that receipt. A Go GET must therefore leave exactly the receipt Python would leave, and the Python answer path must be able to consume it.

Stored contract for `users/{uid}/review_answers/{sha256(item_id)}` (`review_store.py:231–250,338–388`):

| Field | Encoding | Written by offer |
| --- | --- | --- |
| `item` | `{'review_encrypted_v1': encrypt(json.dumps(model_dump(mode='python'), default=…), uid)}`. Datetimes become `{'__review_datetime__': isoformat}`. | yes |
| `source` | Same envelope | yes. The entity page writes `{}` (`entity_pages.py:365`). |
| `version` | Plain string | yes |
| `state` | Plain `'offered'` | yes |
| `answer_hash`, `day`, `applied` | Plain | removed. The offer is a full `set`, not a merge. |

Item shape differs by route. `GET /v1/review/items` and `/v2/review/items` validate proposals as `ReviewItemV2` and store that dump (`utils/review.py:177`). The entity page validates the same proposal as a v1 `ReviewItem` and stores that dump with `source={}` (`entity_pages.py:361,365`). Go writes the shape of the route it serves, so alternating entity-page and `/v2` GETs can rewrite one receipt between the two shapes, exactly as Python does.

Offer transaction (Go uses one `docstore.Fenced` call for each item; the fence is an approved Go departure, not Python parity, per the [custody answer](../integration/answers/memories-review-source-authority.md)):

1. Read the receipt in the transaction and decode it with `crypt.Codec.Open`.
2. If `state == 'applying'`, skip the item. Do not list it.
3. If `state` is `answered` or `uncertain` and `version` is the version just computed, skip it.
4. Otherwise `Set` the whole document as in the table above, encrypting with `crypt.Codec.Seal`, and list the item.

Hard gates before Go writes any offer:

- **Version byte parity.** Speaker and task items use `version = sha256(json.dumps(source, sort_keys=True, default=str, separators=(',', ':')))` over Pydantic `model_dump(mode='python')` (`review_store.py:54–55`, `utils/review.py:155–156,173–174`). The Go encoder must reproduce Python's `str()` for each value type: datetimes as `YYYY-MM-DD HH:MM:SS[.ffffff]+HH:MM`, str-enums by value, float `repr`, `ensure_ascii` escapes and key order. If one source gets a different version under Go, a Go GET re-offers an item that Python already answered: the terminal receipt returns to `offered`, and the user is asked again and charged again. Test with a golden fixture of Python fingerprints, one for each source kind, including naive and aware datetimes, enums, floats and non-ASCII text.
- **Envelope parity.** The Python decoder must read a Go-written `item` or `source`. The Go decoder must read a Python-written one, including legacy plaintext fields, which `decode_doc` passes through unchanged. Test both directions against the emulator before wiring routes 1, 2 and 4, for both item shapes: the `ReviewItemV2` dump with its source, and the entity page's v1 `ReviewItem` dump with `source={}`. Include an entity-page then `/v2` then entity-page alternation on one proposal.
- **Proposal versions** are stored strings (`proposal['evidence_version']`). Go copies them byte for byte.

Order and count, which parity must match:

- Sources are listed in this order: speaker prompts, then pending task candidates (at most 100, `utils/review.py:162–174`), then pending proposals (newest first, at most 100, `review_store.py:216–222`), with the Dream and agent visibility filters at `utils/review.py:175–184`.
- Spelling enrichment runs on each item before its offer (`utils/review.py:195–199`).
- Only the top three items after ranking are returned (`:47–61,202`), but **every eligible source is offered**. A receipt can therefore exist for an item the client did not see, and the Python answer path accepts it. Go keeps this behavior. Offering only the ranked items would be an approved departure, not a refactor.
- When `remaining_today == 0`, no source is read and nothing is offered (`utils/review.py:189–191`).
- The entity page offers proposals in `list_proposals` order. It skips `agent_proposal`, offers the first same-person item that touches an identity, and stops at the first offer that succeeds (`entity_pages.py:357–367`). It does not consult `remaining_today`.

Mixed-version direction matrix (each is an emulator test before cutover):

| Lists | Answers | Expected |
| --- | --- | --- |
| Go | Python | `begin_answer` sees `offered` and the same `item`, `source` and `version`, and reserves a slot |
| Python | Go (Slice B item answers, not in this dossier) | Out of scope. Python stays the only answer writer. |
| Go | Python, then Go lists again | A terminal receipt with the same version is not re-offered |
| Python, then Go | Python | Go re-offers over Python's `offered` with an identical decoded payload |
| Go lists while Python answer is `applying` | — | Go skips the item and does not write |
| Entity page and `/v2` alternate on one proposal, each runtime in turn | Python | Each GET leaves its route's shape (v1 `ReviewItem` with `source={}`, or `ReviewItemV2` with its source). `begin_answer` accepts whichever shape is current |
| Go lists; account deletion starts mid-GET | — | Offers committed before the deletion fence stay; no offer lands after it, and the GET answers the retryable 503 (§5) |

### 2.2 Cursor durability

| Cursor | Owner | Durability contract |
| --- | --- | --- |
| Review changes `cursor` (route 3) | Opaque `change_id`, at most 256 characters | Valid while `review_changes/{sha256(cursor)}` exists and `created_at ≥ now − 30d` (`review_changes.py:518–522`). It is not signed, and it may name a row that the filters drop. `next_cursor` is `rows[29].change.change_id`, the physical row boundary, emitted only when the query returns 31 rows (`:523,539`). Go keeps the same raw-ID contract, so a cursor issued by Python pages correctly on Go and the reverse. |
| Spaces `cursor` on changes (route 6) | Integer `last_seq` | Pure read. 425 `cursor_ahead_of_head` when `cursor > head`, and 425 `cursor_below_floor` when `cursor < floor` (`feed.py:112–116`). `next_cursor` is the last returned `seq` if the page is full, otherwise `head` (`:145`). |
| Snapshot `page_token` (route 7) | Signed HTTP envelope over an internal keyset | The envelope is `base64(json.dumps([entity, entity_id, hmac]))` using Python's default separators. The HMAC is computed over `json.dumps(['spaces:snapshot:v1', sid, since, entity, entity_id], separators=(',', ':'))` (`routers/spaces.py:130–141`). Both `json.dumps` calls use Python's default `ensure_ascii=True`, so Go must escape non-ASCII the same way in the envelope and in the HMAC payload for byte-identical tokens. A secret shorter than 32 bytes gives 503 `snapshot_signing_unavailable`. A bad token gives 422 and charges the **start** bucket (`:161–174`). Go must emit and accept byte-identical tokens, so that pages from different runtimes interleave. The token binds no epoch: clients restart when the epoch changes (`feed.py:157–167`). |
| Device cursor ack (route 8) | `(space_id, device_id) → last_seq` | Durable when the `set_cursor` transaction commits: head locked `FOR UPDATE`, floor and head checks, `greatest()` upsert (`feed.py:215–233`). The response is a second read that joins cursor and head and excludes a tombstoned head (`routers/spaces.py:266–274`). If that join comes back empty, the result is 503 `cell_space_unavailable`, even though the upsert committed. Go may run both steps in one transaction under the head lock. The ack is then the same view at the same lock. The difference cannot be observed in serial replay, and a concurrent test must accept both orders. |

### 2.3 Read paths and boundaries

- **Changes (3).** The query is `created_at ≥ now−30d`, ordered by `created_at` descending then `__name__` descending, limit 31. The cursor check is a direct get. One `users/{uid}` read decides Dream eligibility. Of the first 30 rows, keep those with `phase == 'applied'` (a missing phase counts as applied) and drop Dream journal keys for accounts that are not eligible. Then build the typed diff with `extract_change_diff`, which never raises and returns `None` on any failure (`review_changes.py:543–552`). Go runs this in one `FencedRead`. The fence is an approved Go departure, not Python parity ([custody answer](../integration/answers/memories-review-source-authority.md)).
- **Entity page (4).**
  - `resolve_entity` follows at most eight redirect hops and raises stale on a cycle. It then resolves the person, the project (with the workstream generation check) or the organization (`entity_pages.py:36–80`).
  - Up to 10 identities are used, including `merged_entity_ids` (`:276`).
  - The page reads the summary cache, then every edge (the graph read cap is 1000, `database/knowledge_graph.py:31–32,264–276`) with an `entity_ref` for each related endpoint, then the 100-row conversation page (`:201–236`) and the facts, which allow at most 20 fact IDs and 20 queries (`:22–27,100–194`). Project tasks, at most 100, are read only for projects. Missing conversations are fetched, at most 100. Then pending proposals and the offer.
  - Go performs every read in one `FencedRead` and the offer in a separate `Fenced` call, after the read transaction ends. Firestore forbids a write in a read-only transaction, and holding the lock set of a read-write transaction across a scan of 1000 edges would contend with the owner's writers.
- **Conversation entities (5).**
  - The conversation must pass the product read boundary (`read_product`: a recording gives `None`) and must be visible.
  - IDs come from `entity_ids`, segment `person_id`s, the workstream, the memory IDs of the conversation, and up to 500 graph nodes that cite the conversation or its memories (`entity_pages.py:239–256`).
  - Each of the first 100 IDs is resolved, and `ReviewNotFound` is skipped.
  - Results are deduplicated by canonical ID and sorted with non-person entries first, then by `casefold` name and then ID. Four are returned (`:259–270`).
- **Spaces (6, 7).** Each read is one `REPEATABLE READ READ ONLY` SQL transaction. The head is read before and after the data query, and the response carries the head and epoch from the second read (`feed.py:109–146,172–213`). Go uses the cell port with the same isolation and statements. The directory check runs first and outside that transaction, as in Python.

### 2.4 Read-cost budgets

Python costs are counted in Firestore document reads (`R`) and writes (`W`), excluding auth and rate-limit work. Go adds one marker read to each `FencedRead` and `Fenced` transaction ([custody answer](../integration/answers/memories-review-source-authority.md)). In the formulas, `P` = speaker prompts, `C` = task candidates (at most 100), `Q` = pending proposals (at most 100), `E` = eligible sources offered, and `h` = redirect hops (at most 8).

| # | Python worst case | Go budget (enforced) | Notes |
| --- | --- | --- | --- |
| 1, 2 | `1` (budget doc) `+ prompt producer + P (conversations) + 2 (control) + C + ≤2C (workstream, evidence conversation) + 1 (user) + Q + agent suppression + spelling-context conversations + 2E (offer read + write)`, with `E ≤ P + C + Q` writes | Python's bound + 1 for the read snapshot + `E` marker reads, with a hard cap of `P + 200` offers | Cost scales with the size of the queue, not with the three items shown. A no-op re-offer still writes. Skipping an identical re-offer write would be a cost departure that needs Captain approval (it changes only `update_time`). |
| 3 | `≤ 1 (cursor) + 31 + 1 (user)` = 33, with a minimum of 1 for an empty query | 34 | Fixed |
| 4 | `(1 + h) + 2 (subject) + 1 (cache) + graph reads at the caps in §2.3 + 1 (org) + 100 (conversation page) + ≤20 queries × ≤30 + ≤40 (memory fetch) + ≤20 (conversations) + [project: 1 + 100] + ≤100 (missing conversations) + Q + offers ≤ Q (2 each)` | Python's bound + 1 marker for the read + 1 marker for each offer. Go counts each read against a `ListReadBudget` sized to this formula and fails closed (500, `read_budget_exceeded`) if a code path exceeds it. Python cannot exceed it. | — |
| 5 | `1 (conversation) + memory-ID query + ≤500 nodes + ≤100 × (1 + h + 2)` | Python's bound + 1 | — |
| 6 | SQL: 2 head reads + floor (2 aggregates) + `≤ limit` feed rows + `≤ limit` docs. Directory: 2 reads | Same | `limit ≤ 500` |
| 7 | SQL: 2 head reads + one union over `≤ limit` rows. Directory: 2. Admission: 1 counter | Same | Invalid tokens charge `spaces:snapshot` |
| 8 | SQL: 1 locked head read + floor + 1 upsert + 1 joined read. Directory: 2 | Same | `feed.py:75–89` |

Before any traffic decision, the parity recorder captures raw reads and writes for each case, as Slice A did.

## 3. Implicit state (A2 and B)

| State | Where | Who reads it | Consequence for Go |
| --- | --- | --- | --- |
| Offer receipt | `review_answers/{sha256(item_id)}` | Answer path, every later GET | §2.1. Shared keys and codec, full-document `set` |
| Daily budget | `review_attention/{UTC day}.used` | GET (`remaining_today`), answer path | Read only in A2. The day is the UTC date at the time of the request. |
| Proposal queue | `review_proposals/*` (`status`, `evidence_version`, `dream_origin`) | GET, entity page, answer finish | Read only in A2 |
| Do-not-redo marker | `review_do_not_redo/{sha256(edit_key)}` | Agent planning, proposal enqueue, GET agent filter | Undo writes it. Redo never clears it (`review_changes.py:474–476`). |
| Journal row | `review_changes/{sha256(change_id)}`: `change.undone`, `phase`, `revision`, `edits`, `edit_key`, `created_at`, typed variants | Changes list, undo and redo | §4. The encrypted content fields are those in `review_store.py:338–348` |
| Ledger head | `memory_state` head `current_head_commit_id` | Every ledger append | §4.1. Commit ID = `sha256(canonical{parent, mutations})` (`memory_ledger.py:629–631`) |
| Account deletion and destructive-operation fence | `account_deletions/{uid}` and the destructive-operation gate | Ledger append (`memory_ledger.py:141–160`), canonical memory apply | Go: `docstore.Fenced` on every write transaction. `FencedRead` on reads. |
| Action-item list version | Redis ticket (`database/action_item_fence.py:33–43`) | Action-item list cache | Undo or redo of action-item edits holds the ticket across the commit |
| Search and vector projections | Typesense and vector index | Search | Post-commit refresh, not transactional (`utils/review_projection.py:6–47`) |
| Cell head, floor and epoch | `space_heads`, `sync_cursors`, `change_log` | Feed, snapshot, cursors | §2.2. `feed.py:75–89` |
| Dream eligibility | `users/{uid}` plus config | GET filters, changes list, answer | One read for each request |

## 4. Slice B: undo, redo and corrections

### 4.1 Writer contract: Python stays the only writer

Go does not serve routes 9–11 until the Captain approves a mixed-version plan in the [Slice B writer request](requests/slice-b-writer.md). The reasons:

1. **The ledger head is shared and hash-chained.** Every generic, transcript and entity-merge reversal appends a commit whose ID hashes the parent head and the mutations. It is appended in the same Firestore transaction that reads the head, runs the builder, writes the targets and journal, and advances the head (`memory_ledger.py:709–845`). A second writer is safe only if it reproduces `_canonical_json`, the `HeadConflict` retry, the legacy privacy fences and the payload that preserves trusted fields (`:141–160`, `_state_head_write_payload`) byte for byte. Today that code has exactly one owner.
2. **Four specialised reversal engines exist.** Memory hygiene, memory edit and memory merge run through the canonical memory-apply authority, and transcript overlays through the transcript pointer. None of them has a Go port.
3. **Post-commit work is not durable.** Search sync, transcript vectors, telemetry and the action-item cache bump run after the commit in process. A Go writer would need a durable handoff, an outbox with retries, before it could guarantee convergence. Python has the same gap; see the crash table.

Mixed-version plan proposed for approval (phase 1 changes nothing in production):

| Phase | Go | Python | Exit gate |
| --- | --- | --- | --- |
| 0 (now) | Does not mount 9–11 | Only writer | — |
| 1 | Shadow: decode the journal and compute the plan (expected, destination, conflict outcome) in `FencedRead`. No writes | Only writer | The plan agrees with the Python outcome in the recorded corpus |
| 2 | Generic path only (§4.2 row G), behind a flag, for one account | Still owns the four special paths. Go routes those journal rows to Python through the gateway | Both-direction emulator tests in §4.4. The ledger commit ID is byte-identical |
| 3 | Special paths, one at a time | Retired path by path | Path-specific proof |

### 4.2 Dispatch and transaction boundaries

`set_undone` first reads the journal outside a transaction, so it can choose the engine (`review_changes.py:319–359`). The 30-day window is checked on that pre-read for the special paths, and inside the transaction for the generic path.

| Row | Selector | Transactions | Idempotency and monotonic token |
| --- | --- | --- | --- |
| G (generic) | No variant key | **One** ledger transaction: read the journal, return no-op if `undone` already matches, generation fences, redo-only witness fences, read each target, exact-row or owned-field compare, read the transcript-overlay dependency, then write targets, journal, marker and ledger commit (`review_changes.py:362–496`). The action-item ticket wraps the transaction. | Repeating the same target state is a no-op that returns the journal. The ledger chain orders the transitions. |
| H (memory hygiene) | `memory_hygiene` | One transaction: compare rows and graph assertions, then commit the canonical items (`review_memory_hygiene.py:335–412`) | `revision` += 1 for each transition. Operation ID `review:{change_id}:{revision+1}:{undone}` |
| T (transcript overlay) | `transcript_overlay` | One ledger transaction, with fingerprint and dependency checks (`review_transcript_changes.py:154–270`) | No-op if `undone` already matches. Ledger chain |
| M (memory edit) | `memory_edit`, no `memory_merge` | Three steps: a `reserve` transaction (sets phase and revision, writes the marker on undo), then an idempotent `amend_user_fact`, then a `finish` transaction that compares the revision (`review_memory_changes.py:88–158`) | Operation ID `uuid5(uid:change_id:revision:desired)`. A retry while the phase still equals `desired` reuses the revision |
| MM (memory merge) | `memory_edit` + `memory_merge` | Same three-step shape: a `reserve` transaction, then ledger appends, then the journal finish (`review_memory_merges.py:99–174`) | Action ID `review:{change_id}:{revision}:{phase}`. The finish is a non-transactional `ref.update` (`review_memory_merges.py:173`), so a Go revision and phase compare on the MM finish is an intentional Go departure, not parity |

Go requirements for every row, at implementation time:

- Each transaction that writes is a `docstore.Fenced` call. Every step of a multi-step row (reserve, finish) is its own `Fenced` call, never a bare write.
- Every terminal journal write compares `revision` and `phase` in the same transaction as the write. For MM this is an intentional Go departure: Python's MM finish does not compare (row MM).
- Rows G, H and T: the marker, the journal transition and the target writes commit together, or none of them commit.
- Rows M and MM: the marker is written in the `reserve` transaction, before any ledger append (`review_memory_changes.py:114–117`, `review_memory_merges.py:123–127`). Go keeps that placement.
- The marker document is `{edit_key, change_id, created_at}` for G, H, M and MM. Row T writes `{edit_key, change_id}` with no `created_at` (`review_transcript_changes.py:238–241`); Go matches each row's shape.
- Exact restore: when a reversal fence exists, the row is replaced whole, missing fields stay missing, and no `DELETE_FIELD` is used (`database/review_exact_undo.py:20–33`, `restored_row`; `review_changes.py:433–436,469–470`).
- A missing or shredded transcript gives 409 `Transcript unavailable`.
- An entity-merge undo uses `split_entity` with the restored documents. Redo uses `merge_entities` with `review_change_id` evidence (`review_changes.py:447–462`).

### 4.3 Entity corrections

- `resolve_entity` runs under the owner (with redirects), then `save_fact` with these provenance values: `source_id` = canonical entity ID, `source_type='explicit_user_statement'`, `write_reason=direct_user_statement`, `subject_scope=third_party`, `user_asserted=True`, and the direct-user authority minted for the request (`entity_pages.py:397–423`). The route answers 204 with no body.
- **Idempotency.** The ledger row ID is deterministic in `action_id` (`knowledge_ledger.py:170–185`). Python uses a new `uuid4` for each request, so every retry appends a new fact. Go keeps that behavior: a parity port must not deduplicate. An `Idempotency-Key` header that maps to `uuid5(uid, canonical_entity_id, key)` is a contract change, proposed in the writer request. It needs Captain and client sign-off.
- **Entity-graph consistency (departure, needs approval).** Python resolves the target outside any transaction and then appends (`entity_pages.py:421–423`). The proposal is that Go resolves the canonical target inside the same `Fenced` transaction that performs the append, and aborts with 409 if the target was redirected or purged in between. That is an intentional departure from Python, listed in the [Slice B writer request](requests/slice-b-writer.md). Without approval Go resolves outside the transaction as Python does. Either way it needs the canonical ledger port (not yet available), which is one more reason route 11 is Slice B.

### 4.4 Required tests before any Go writer

- Undo and redo for each row type, run in both directions: Python undoes and Go redoes, and Go undoes and Python redoes. Expect an identical journal, targets, marker and ledger commit ID.
- Concurrent undo and redo on one change, and repeated undo: exactly one transition, and every other request either returns the no-op or gets 409. The both-direction concurrency parity tests do not apply to the MM finish, where Go's compare is a departure (§4.2); test Go's MM finish against its own contract.
- Account deletion set between the pre-read and the commit: no write lands, including the reserve step. `ErrOwnerDeleting` maps to the existing retryable 503.
- Crash injection at each step boundary in rows M and MM: the retry converges on a single append.
- Correction against a target that is redirected or purged concurrently: 409, and no assertion is written. Only if the §4.3 departure is approved.

## 5. Crash and race table

| Interruption or race | Routes | Required behavior |
| --- | --- | --- |
| Account deletion starts during a GET that offers | 1, 2, 4 | Approved Go departure: each offer `Set` runs inside `docstore.Fenced`. If the marker blocks, the item is not offered and the request fails with the retryable 503. Nothing is written after the wipe. |
| Offer refresh races an answer reservation | 1, 2, 4 | Python's transactional skip of `applying` and same-version terminal receipts holds under the Go writer. Firestore contention retries the whole transaction. |
| A Go offer is read by the Python answer path | 1, 2, 4 | Same key, envelope and version (§2.1). Otherwise the answer path returns 409 stale or `not offered`, which is a parity failure |
| Crash between offers in one GET | 1, 2 | Offers already written stay. The next GET rewrites them or skips them. Each receipt is independent, so there is no partial state across items |
| The cursor row is deleted or ages out between pages | 3 | 409 `Invalid change cursor`. The client restarts at page 1 |
| The epoch changes or the space is purged between snapshot pages | 7 | The next page reads the head fence and returns 503, or the client sees the epoch change and restarts. The token carries no epoch |
| The head advances or the space is tombstoned between the cursor upsert and the ack read | 8 | Monotonic `greatest()`. A tombstone in the gap gives 503 after the cursor committed. That is harmless, because the purge deletes the row |
| Undo races redo or the original edit | 9, 10 | Serialization through the ledger head (G, T) or `revision` and `phase` (H, M, and the MM reserve; the Go MM finish compare is a departure, §4.2). Owned-field compare, 409 on a newer edit, no-op on a repeated state |
| Crash after a reserve and before an append | 9, 10 (M, MM) | The phase stays `undo` or `redo`. A retry with the same direction reuses the revision and the operation ID. The opposite direction gets 409 `in progress` until that happens |
| Crash after the commit and before the projection or cache work | 9, 10 | The ledger and journal are authoritative. Search, vector and cache state converge only on a later edit. For a Go writer, this needs a durable post-commit outbox before cutover (§4.1) |
| Response lost after the commit | 9, 10, 11 | Undo and redo: the retry sees `undone` already set and returns the journal. Correction: the retry appends a second fact (§4.3) |
| Entity redirected or purged during a correction | 11 | Python resolves outside the append. If the §4.3 departure is approved, Go resolves and appends in one fenced transaction, or returns 409 |

## 6. Open requests

- [Slice A2 offer receipts and read ports](requests/slice-a2-offer-receipts.md)
- [Slice B mixed-version writer](requests/slice-b-writer.md)
