DESIGN: Port the 18 owned action-item routes to one Go API unit whose reads use `ReadTenant` or owner-fenced aggregates and whose writes use `Fenced`, whose list cache and writer tickets keep Python's Redis keys, and whose after-response work becomes one state-derived queue job recorded before the write commits.

Lane `gp-16-actionitems`, unit `action-items`. Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was written against `325ade58b06`; every `path:line` below is at `e9e08bd04a0`). Status: draft, staged, nothing here is deployed.

D4 audit against `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c` found one relevant change in the Python sources. After an update, toggle or reminder sync commits a completion field, a separate fenced transaction updates the source conversation’s linked and matching legacy rows. A changed array gets a fresh `user_action_items_revision`, invalidates the people stats generation and invokes the configured `SyncConversation` search hook. The task remains committed if the mirror fails. Wire the hook before enabling those writes. The 90 synthetic request fixtures live in the adapter’s `testdata` directory for standalone testing.

## [Admission](../apix/readonly-unlock-inventory.md)

Six owner GETs are pure reads and the list maintains a cache. All seven
require activity hooks, including on list cache hits. The public share
preview and acceptance use `ReadGrantedActionItems` after verifying the Redis share.

Point reads and ordinary scans use `ReadTenant`. List bucket detection and
conversation counts use `FencedRead` with the caller's tenant because
`TenantReadTx` lacks `CountChildren`. This keeps counts and rows in the same
snapshot without replacing aggregations with full scans.

## Python behaviour being replaced

The Python router declares 19 routes over `users/{uid}/action_items/{id}`.
[Round 9](../integration/answers/round-9-h6.md) assigns route 15 to Conversations Write.
The table keeps the Python route numbers.

| # | Route | Handler | What it does |
| --- | --- | --- | --- |
| 1 | `PATCH /v1/action-items/batch` | `routers/action_items.py:209-218` | Sets `sort_order`/`indent_level` on up to 500 items, each as its own unconditional `update` (`database/action_items.py:1665-1692`); an id with neither field is a no-op, a missing document is reported in `missing_ids`. No deleted or locked check. |
| 2 | `GET /v1/action-items/pending-sync` | `:240-256` | Two bounded queries (`sync_requested == true` limit 50; `export_platform == apple_reminders and exported == true` limit 100), filtered in process (`database/action_items.py:1097-1136`). |
| 3 | `PATCH /v1/action-items/sync-batch` | `:259-354` | Up to 100 items. Reads each item to skip missing, deleted and locked ones, writes each survivor separately, re-indexes changed descriptions, re-reads each changed item to reconcile its reminder. |
| 4 | `POST /v1/action-items` | `:376-430` | Validates links and source conversation, creates in a transaction that reads the account generation and honours `Idempotency-Key` (`database/action_items.py:1402-1481`), re-reads, sends the reminder message, indexes the vector, submits auto task sync to an executor. |
| 5 | `GET /v1/action-items` | `:582-696` | Rate-limited list (`action_items:list`, 12/min, `utils/rate_limit_config.py:196`). Stale-client refusal, hot-client ceiling, Redis page cache with ETag/304, then the bucketed bounded read (`database/action_items.py:658-793`) under a `ListReadBudget`. |
| 6 | `GET /v1/action-items/search` | `:699-712` | Embeds the query, asks the vector index for ids, batch-gets them, drops locked items. |
| 7 | `GET /v1/action-items/ids` | `:715-748` | Every id (no field reads), or the non-deleted ids of one `completed` bucket. |
| 8 | `GET /v1/action-items/{action_item_id}` | `:751-759` | One read; 404 when missing or `deleted`, 402 when `is_locked` (`:180-191`). |
| 9 | `PATCH /v1/action-items/{action_item_id}` | `:762-842` | Validity read, link check, write (`database/action_items.py:1555-1625`), vector re-index on a new description, re-read, reminder reconcile, product events. |
| 10 | `PATCH /v1/action-items/{action_item_id}/completed` | `:845-895` | Validity read, write, re-read, reminder reconcile, and a push to the sharer when the request completes a shared task that the validity read saw as not completed (`:880-892`). |
| 11 | `DELETE /v1/action-items/{action_item_id}` | `:898-914` | Validity read, existence read, hard delete, vector delete, reminder cancel. 204. |
| 12 | `POST /v1/action-items/batch-delete` | `:921-949` | Up to 10,000 ids. Locked preflight in batch-gets of 500, then unconditional deletes in batch commits of 499 (`database/action_items.py:1707-1729`); every requested id is reported deleted. |
| 13 | `GET /v1/conversations/{conversation_id}/action-items` | `:957-972` | Conversation gate (404 missing/deleted/recording, 402 locked), then the list reader with a conversation filter and no limit (hard cap 2,000). |
| 14 | `GET /v1/conversations/{conversation_id}/action-items/count` | `:981-996` | Conversation gate, two count aggregations and a stream of the soft-deleted subset (`database/action_items.py:862-896`). |
| 15 | `DELETE /v1/conversations/{conversation_id}/action-items` | `:1004-1025` | Conversations Write owns the live description-based delete. Action Items dropped its bulk-delete mount. |
| 16 | `POST /v1/action-items/batch` | `:1028-1087` | Up to 400 items in one transaction (`database/action_items.py:1483-1553`), re-read each, reminder message for each with a due date, batch vector index. No auto task sync. |
| 17 | `POST /v1/action-items/share` | `:1103-1119` | Validates 1–20 own items, stores `task_share:{token}` in Redis for 30 days (`database/redis_db.py:1453-1460`), returns `{url, token}`. |
| 18 | `GET /v1/action-items/shared/{token}` | `:1122-1148` | Public. Reads the share, then the sharer's items; returns description and `due_at` of the non-deleted, non-locked ones. |
| 19 | `POST /v1/action-items/accept` | `:1151-1228` | Reads the sharer's items, marks the acceptance in a Redis set, copies the items into the caller's list in one transaction, undoes the mark when nothing was created. |

Shared behaviour:
- **Read normalisation** (`database/action_item_codec.py:87-120`): null `completed` is dropped; `status` defaults from `completed`, `completed` from `status`; `owner` `unknown`, `source` `legacy`, `provenance` `[]`, `sort_order` 0, `indent_level` 0; the four timestamps are coerced to UTC, an unparseable string timestamp is dropped.
- **Write normalisation** (`action_item_codec.py:13-84`): `due` is validated and decides `due_at`; a partial write that sets `due_at` without `due` clears `due`; `status` and `completed` are reconciled and must agree; create defaults as on read; a partial write drops null for the seven non-nullable fields; timestamps become aware UTC.
- **Response model** (`models/action_item.py:237-319`): unknown stored fields are ignored, `task_id` defaults to `id`, a stored row that fails validation is skipped on list routes (`routers/action_items.py:145-156`) and is a 500 on single-item routes.
- **Protection**: action items are **not** encrypted at rest. Neither codec function calls an encrypt or decrypt helper, and `git grep -n -i -e encrypt -e data_protection -- backend/database/action_items.py backend/database/action_item_codec.py backend/routers/action_items.py` is empty. The owner's `data_protection_level` does not change the stored bytes.
- **Writer fence** (`database/action_item_fence.py:14-41`, `database/action_item_versions.py:21-95`): every commit is bracketed by a Redis ticket. `begin` sets `external-action-items:v1:{sha256(uid)}` to `!busy` and adds a random ticket to the hash `…:writers`; `finish` removes the ticket and, when the hash is empty, publishes a fresh random version. A reader of the Developer page cache gets no version while any ticket is open. An uncertain Redis reply stores `poison` in the hash, which keeps the version busy. The ticket excludes nothing: two writers overlap freely.
- **List cache** (`database/action_items_cache.py`): version counter `ail:ver:{uid}` (INCR + 7-day expiry after every committed write, `:106-122`), entries `ail:{uid}:{version}:{sha256(params)[:16]}` holding `{etag, body}` for the TTL (30 s default, `ACTION_ITEMS_LIST_CACHE_TTL_SECONDS`), weak ETag over the body. Fail-open on every Redis error.
- **After-write hooks in the store**: `after_write('action_items')` marks the item dirty for the Dream agent when `mode() != 'off'` (`database/dream_dirty.py:32-62`); deletes purge proactivity items sourced from the task (`database/action_items.py:1029-1032`, `database/proactivity.py:711-727`); a completion records a follow-up outcome (`database/action_items.py:1328-1334`).
- **Contention**: creates and linked updates run in a transaction retried up to five times; exhaustion is a 503 `Service temporarily unavailable` (`routers/action_items.py:398-399`, `database/firestore_transaction_retry.py:53`).

Prod configuration that decides behaviour, and what I could not read: the values of `FIRESTORE_READ_LEVERS` (`action_items_page`, `action_items_ttl120`), `ACTION_ITEMS_LIST_CACHE_TTL_SECONDS`, `ACTION_ITEMS_PAGE_CACHE_TTL_SECONDS`, `ACTION_ITEMS_LIST_STALE_CLIENT_REFUSE`, `ACTION_ITEMS_LIST_HOT_CLIENT_MAX`, `ACTION_ITEM_SOURCE_LINKS_ENABLED`, `OMI_DEV_ACTION_ITEMS_SKIP_NOOP_WRITES_ENABLED`, `DREAM_AGENT_*`, `OMI_LIST_READ_BUDGET_SECONDS`, `HTTP_GET_TIMEOUT`, `OMI_SHARE_BASE_URL` in the production values files were **not read** (no production access in this lane). Go takes each as a typed config value with the Python code default; the levers default off in code (`config/firestore_read_levers.py:83-98,129`) and a comment says the page TTL override is 30 s in prod (`database/action_items_cache.py:97`).

Route policy: only route 14 has a manifest entry (`backend/route_policy_manifest.yaml`, `data_domain: conversations`). The other 17 owned routes are on `route_policy_legacy_missing_routes.txt` and are **policy first stated in Go**: `AuthFirebaseUser`, surface app, data domain `action_items`, default timeout, rate limit `action_items:list` on route 5 and none elsewhere; route 18 is `AuthNone`, surface public.

### Subtract first: not ported

| Python | Why not | Evidence |
| --- | --- | --- |
| `FirestoreActionItems.create/update/_mutation/stage_write/sync_page/list/purge`, `restore_channel_write`, `retire_action_items_for_conversation`, `batch_set_sync_requested`, `unlock_all_action_items`, `get_daily_score`, `get_scores`, `get_active_action_item_by_description`, `iter_all_action_items` (`database/action_items.py`) | Not called by this router; they serve candidates, chat edits, messaging undo, billing unlock, scores and account export, which are other units. | `git grep` for each name: no hit in `routers/action_items.py`. |
| `expected_chat_state` branch of `update_document` (`:1616-1619`) | The router never passes it (`routers/action_items.py:791`). | Same. |
| `document_id`, `reuse_finished=False` on create | The router passes neither (`:395`). | Same. |
| Developer-route metrics inside the list reader (`observe_action_items_rows`, `database/action_items.py:476-477,733-734,790-791`) | Only when the budget route is `developer-action-items`; this router uses `action-items`. | `routers/action_items.py:636`. |
| `probe_filtered_legacy`, `extra_fields` reader options | The router leaves both at their defaults. | `routers/action_items.py:637-648,969`. |
| `record_product_event` (`:429,841,894,914,948,1086`) | A process-local request counter; the shell's `omi_api_requests_total{unit,route,...}` carries the same count per route. | contracts §5. |
| Task integrations, recommendations, staged tasks, candidates, LLM extraction | Out of scope by the brief; a later lane. | Brief. |

Not ported in this draft and **not** dead (listed again under "Not done" in the report): the `Task Assignee Corrected` telemetry event (`routers/action_items.py:807-824`), which needs the pre-write owner that a state-derived job cannot recover; request `requests/product-telemetry.md`.

## Reads

| Store | Path or key | Who |
| --- | --- | --- |
| Firestore | `account_deletions/{uid}` | `docstore`, first read of every fenced transaction |
| Firestore | `users/{uid}/action_items/{id}` and bounded projected scans of `users/{uid}/action_items` | every route |
| Firestore | `users/{uid}/task_intelligence_control/state` (`account_generation`) | creates (routes 4, 16, 19) |
| Firestore | `users/{uid}/goals/{id}`, `users/{uid}/workstreams/{id}` | creates and updates that carry a link |
| Firestore | `users/{uid}/conversations/{id}` (`deleted`, `is_locked`, `recording`), `users/{uid}/conversations_v3_undo_removals/{id}` path as Python builds it | routes 13–14, and creates with a `conversation_id` |
| Firestore | the sharer's `users/{sender}/action_items/{id}`, and `users/{sender}/deleted_conversations/{id}` for each source conversation they name | routes 18, 19: a cross-tenant read, see request `share-grant-read.md` |
| Redis | `ail:ver:{uid}`, `ail:{uid}:{version}:{fp}` | route 5 |
| Redis | `task_share:{token}`, `task_share:{token}:accepted` | routes 17–19 |
| Redis | the rate-limit buckets `action_items:list` (shell) and `action_items:list_hot_client` (port) | route 5 |
| External | embedding call + vector query (`ns` `ACTION_ITEMS_NAMESPACE`) | route 6, through a port; identity `call.Operation("search")` |
| External | Firebase Auth display name | routes 17 (inline, read-only), 10 (inside the job) |

## Writes

| Store | Path or key | Who |
| --- | --- | --- |
| Firestore | `users/{uid}/action_items/{id}` create, update, delete | routes 1, 3, 4, 9–12, 16, 19; always inside `Store.Fenced` |
| Redis | `external-action-items:v1:{sha256(uid)}` and `…:writers` (ticket begin/finish, Python's three Lua scripts byte for byte) | every Firestore commit |
| Redis | `ail:ver:{uid}` INCR + EXPIRE 604800 | after every commit that changed a document |
| Redis | `ail:{uid}:{version}:{fp}` SET EX ttl | route 5 on a complete page |
| Redis | `task_share:{token}` SET EX 2592000; `task_share:{token}:accepted` SADD/EXPIRE/SREM | routes 17, 19 |
| Postgres queue | one job of kind `action_item_effects`, key from `call.Operation("effects")`, meta = item ids and the reconcile set, never content | every mutating route |
| Nothing else | no bucket, no new Firestore collection, no new table | |

## Cost per unit

Firestore document reads (R) and writes (W) for one request. `m` is the deletion-marker read `docstore` adds to every fenced transaction; Python pays the same check in its HTTP gate (`utils/other/endpoints.py:121`), cached under lever `deletion_marker_cache`, so `m` is 1 in Go and 0–1 in Python. N is the number of items in the request, P the page demand (`offset + limit + 1`, capped 2,000).

| Route | Python today | Go design |
| --- | --- | --- |
| 1 batch reorder | 0 R, N W | m + N R, N W in one transaction: each entry that sets a field is read so that a missing id is reported and never created, and so the whole batch commits or none of it does (AI-2). N more reads than Python; the route carries at most 500 entries |
| 2 pending-sync | ≤150 R | m + ≤150 R |
| 3 sync-batch | N pre-reads + ≤N completion reads + ≤N re-reads, N W | m + N R, ≤N W, one transaction |
| 4 create | control 1 R + idempotency query ≥1 R + source conversation 1 R + undo marker 1 R + re-read 1 R, 1 W | m + control 1 R + the same conditional reads, 1 W; no re-read (the response is built from what was written) |
| 5 list, cache hit or 304 | 0 R | 0 R (the cache is consulted before any Firestore call) |
| 5 list, miss, `completed` set | ≤ P + 32 R | m + the same |
| 5 list, miss, default | active ≤ P + 32, then when short: 2 count reads (per 1,000 index entries), a legacy scan of ≤ max(8P, 128) only if the counts differ, then completed ≤ (P − active) + 32 | m + the same (`Tx.CountChildren`, both counts in the list's one snapshot; `bucketReader.hasLegacyRows`). As in Python (`database/action_items.py:745-771`) only a list with no conversation or date filter asks the counts; a filtered list that is short always runs the legacy scan. A count that fails fails the read; Python falls back to the scan (`:625-633`). |
| 6 search | vector hits H: H R | m + H R |
| 7 ids | one read per 500-id page with no fields (`select([])`) or per document in the bucket | the same pages; `ScanChildren` refuses an empty projection, so the all-ids scan projects `completed` (same billed reads, a few more bytes) |
| 8 get | 1 R | m + 1 R |
| 9 update | validity 1 R + store 1 R + re-read 1 R (+ links), 1 W | m + 1 R before the write (the goal and workstream the item would end up with are validated outside the transaction, as in Python), then m + 1 R, 1 W in the write's transaction (+ links): one read fewer than Python |
| 10 toggle | 3 R, 1 W | m + 1 R, 1 W |
| 11 delete | validity 1 R + existence 1 R, 1 W | m + 1 R, 1 W |
| 12 batch-delete | N R preflight, N W | up to 499 ids: m + N R, N W in one transaction. More than 499: Python's N R preflight for the whole request (m per 500) first, then m + N R, N W per 499-chunk, so a locked item anywhere refuses the request before anything is deleted |
| 13 conversation list | conversation 1 R + list as route 5 default with P = 2,000 | m + the same |
| 14 conversation count | conversation 1 R + 2 counts + deleted subset | m + the same, in one snapshot (`Store.Count`: two `Tx.CountChildren` and a two-field scan of the soft-deleted subset) |
| 16 batch create | control 1 R (+ links, sources), N W, N re-reads | m + control 1 R (+ links, sources), N W, no re-reads |
| 17 share | N R | m + N R |
| 18 shared preview | N R of the sharer + S R, the deletion markers of the S ≤ N distinct source conversations of the tasks that are not deleted or hidden (from 10 sources on, a query for any marker comes first and ends the check when there is none) | m + N R + S R, through the share-grant read, in one snapshot |
| 19 accept | 2N R + ≤2S R of the sharer (rows and markers again after the claim), control 1 R, N W | m + N R + S R of the sharer once, m + control 1 R, N W |

Paid calls: route 6 makes one embedding call per request (Python and Go). Vector upserts (routes 3, 4, 9, 16, 19) are one embedding call per changed description in Python, made in the request; in Go the job makes them, keyed by the job's operation, so a client retry with the same `Idempotency-Key` embeds once (D7). Queue cost: one Postgres row per mutating request.

## The production number that would prove it

`omi_firestore_reads_total{family="action_items_list"}` divided by `omi_api_requests_total{unit="action-items",route="/v1/action-items",status_class="2xx"}` over the same hour: documents read per list request, Go cohort against Python cohort; it must not rise. For the writes: the count of committed action-item writes whose effects job is absent 5 minutes later (`queue_jobs` by kind `action_item_effects` joined to the write count from `docstore.Accounting` for `users/action_items`) must be zero; Python has no equivalent because a lost executor submission leaves no record. Not fetched.

## Implicit state

| Implicit thing in Python | Where | Go |
| --- | --- | --- |
| The list cache is correct only if every writer bumps `ail:ver:{uid}`. Writers outside this router (conversation processing, candidates, chat tools, MCP, task sync) do it through `database/action_items.py`. | `action_items_cache.py:106-122` | The bump and the ticket live in one adapter function, `commit`, that every write method of `actionitemstore` goes through; there is no write method without it (test `TestEveryWriteMethodBumpsTheListVersionAndClosesItsTicket`). A Go writer in another unit must use the same function: `actionitemstore.Invalidator` is exported for that. Go finalization does not write this collection today (`git grep -n -i action_item -- backend-go/internal/adapters/finalizationdocs` shows only a read of the conversation's embedded `structured.action_items`), so there is no second Go writer yet; when one appears it takes `Invalidator` through `cmd` wiring. The TTL (≤300 s) stays the bound for a writer that forgets. |
| A cached page is addressed by the version read *after* the Firestore read unless the page lever is on. | `routers/action_items.py:543-579,635` | Go always pins the version before the read and stores only if it is unchanged after (the lever-on behaviour); a page computed before a concurrent write can no longer be stored under the newer version. Same wire, fewer stale pages; no case can observe it in one request, it is covered by `TestAPageReadBeforeAWriteIsNotStoredUnderTheNewVersion`. |
| Executor submissions that outlive the request: auto task sync (`routers/action_items.py:423-427`). In-request best-effort calls whose failure is swallowed: vector upsert, FCM reminder messages, dream dirty mark, proactivity purge, follow-up completion. | router and store | One job, `action_item_effects`, see "Durable effects" below. Nothing runs after the response. |
| Process-local caches: the lazily built bounded Redis client (`action_items_cache.py:71-74`), the lever JSON parse (`firestore_read_levers.py:101`), `ACTION_ITEMS_LIST_HOT_CLIENT_MAX` read at import. | — | Config is parsed once in `mount_actionitems.go`; the Redis client is the binary's. No package state. |
| Ordering: the default list is two or three bounded prefixes re-sorted in process, then sliced by `offset`. A concurrent insert shifts every later offset. | `database/action_items.py:438-447,789-793` | Unchanged (see Departures, declined). The sort is a pure rule with a total order: Go adds the document id as the final key so equal sort keys cannot reorder between two identical requests (Python's `list.sort` is stable over Firestore's `__name__` order, which is the same order). |
| Missing fields on old documents: `completed` absent or null, `status` absent, `deleted` absent on almost every row, string timestamps. | `action_item_codec.py:87-120`, `action_items.py:238-242` | `rules.Normalize` is the port of `prepare_action_item_for_read`, with one case per default; the stored struct uses pointer and `any` fields so absent, null and present are three values. |
| Write order inside one request: validity read, then write, with nothing tying them. | `routers/action_items.py:771-791` | One transaction (departure AI-1). |
| Clock: `datetime.now` is read up to four times per request (`completed_at`, `created_at`, `updated_at`). | router and store | One `clock.Clock` reading per request, passed down. |
| The share acceptance mark is taken before the copy and undone on failure; a crash between leaves the mark. | `routers/action_items.py:1182-1220` | Kept, see the table below. |

## The writer fence

**What a ticket is.** A random id in the Redis hash `external-action-items:v1:{sha256(uid)}:writers`, held from just before a Firestore commit to just after it, whatever the outcome. While any ticket is in the hash the Developer page-cache version reads `!busy`, so no page is served or stored across a write. It is a cache-coherence fence, not mutual exclusion.

**Who takes it.** Every committer of the collection: this router through `FirestoreActionItems._fence` and `_document_write` (`database/action_items.py:1375-1400`), and the writers listed by `git grep -l fenced_action_item_commit` (candidates, chat edits, goals, workstreams, review changes, staged tasks, space store, deletion, completion backfill, refresh).

**What an API write does when another writer holds a ticket.** Nothing different: it adds its own ticket, commits, removes it. The version stays busy until the last ticket is gone, then becomes a new random value. No writer waits and none is refused.

**Go, same interleaving.** `commit` (`actionitemstore/write.go`) runs Python's `_BEGIN` script, then the fenced transaction, then `_END` with its own deadline whatever the transaction returned, so a ticket is released on error and on cancellation. A Redis failure at begin is recorded as an unanswered ticket and `_END` is still attempted with the same arguments Python sends (`ticket[1] = 0`), which poisons the hash exactly as Python does. Go and Python writers therefore share one writers hash and see each other's tickets.

**The exclusion that does exist is Firestore's.** Python writes an unlinked update with a blind `update` after a separate read (`database/action_items.py:1603-1621`); two writers of one item are last-writer-wins per field and neither is told. In Go every single-item mutation reads and writes in one fenced transaction, so the decision (exists, not deleted, not locked, completion timestamp kept) is made against the state it overwrites. See the race table for who wins.

## Durable effects (D2)

One job kind, `action_item_effects`. Its input is references only: the item ids and which derived stores to reconcile (`vector`, `reminder`, `task_sync`, `proactivity`, `followup`, `dream`, `share_completion`). Its work is state-derived: it reads each item and makes the derived store match (item present with a description: upsert the vector; absent: delete the vector, cancel the reminder, purge proactivity items; open with a due date: send the schedule message, else the cancel message). Running it twice, late, or for a write that never committed is harmless.

Order in the request: **enqueue as `Initializing` → fenced Firestore write → `Scope.Activate` → response.**

As built these are three steps and two tenant admissions (`admitEffects`, then the write, then `settleEffects` in `actionitemstore/effects.go` and `write.go`), not one admission around all three as first sketched. The architecture check refuses a closure that captures the request capability unless it is called on the spot, and the fenced write needs that capability, so it cannot run inside the `Store.Tenant` callback. What the single admission would have added is that a queue erase waits for the write. Without it the order still holds: the job row exists before the write can commit; an account deletion writes the Firestore marker before it erases the queue, so a write that starts after the erase is refused by the fence; and a settle that finds the tenant erased returns `apix.ErrAccountErased`. Request `requests/tenant-callback-capability.md` asks for the single admission back.

Why this and not an outbox document: an outbox entry in the write's own transaction is atomic with the write, but it is a second document per mutation (a new Firestore collection that Python's deletion and export do not know, one more billed write and one delete per request) plus a sweeper that scans every owner for stranded entries. The queue already has the durable record and the sweeper: a job inserted as `Initializing` is revisited by a worker after one second "in case admission died" (`internal/queue/scope.go`, `initialSchedule`). Because the job row exists before the write can commit, there is no instant at which a committed write has no record.

The one rule this needs (custody: absence of a record is never proof the other side will not commit later): a worker that claims the job while it is still `Initializing` may **not** settle it until the admission can no longer commit. The job's meta carries the admission's start time; a Firestore transaction cannot commit more than 270 s after it began (the transaction lifetime that `database/firestore_transaction_retry.py:55-60` also relies on), so the worker yields until `start + 300 s` and only then reconciles and settles. Before that instant the only path to work is `Activate`, which the request issues after its commit returned. A reconcile that ran early would settle the job, `Activate` on a settled job is a no-op, and the effects of a commit that landed afterwards would be lost; the yield closes that.

The one effect that is an event rather than state, the "Task completed" push to the sharer (`routers/action_items.py:880-892`), is made state-derived by a marker: the request's completion write stamps `completed_at` with the request's single clock reading, the job meta carries that instant, and the job notifies only when the stored item is completed, has `shared_from.sender_uid`, and its `completed_at` equals the marker. An item that was already completed keeps its earlier `completed_at` (`database/action_items.py:1609-1610`), so the marker cannot match and nobody is notified twice. The push itself is keyed by the job's `Operation`.

As built, three details of the admission:

- **Job key.** `action_item_effects:{call.Operation("effects:" + hash of the item ids)}:{chunk}`. A retry with the same `Idempotency-Key` that names the same items maps to the same job.
- **No document change.** The request removes its initializing job with `Scope.CancelInitialization`. A single-item update that supplies the existing description still activates the vector refresh. An existing job from an earlier attempt is activated in case that attempt died after committing.
- **A keyed create retry.** The creation transaction returns the saved row. Admission uses that row's original job key, so a missing job is started and an existing job keeps custody of the same vector operation. Other writes may record a fresh job if an earlier request with the same key already left admission.

`actionitemstore` holds admission and vector reconciliation. Parity wires it to a local vector fixture and drains the real queue before measuring Firestore. The remaining production worker wiring is in [the effects request](requests/effects-job-family.md).

### Action-item vector effects

The optional Pinecone adapter has no production binding.

The index uses namespace `ns4`, IDs of the form `<uid>-ai-<item>`, and Unix seconds
for creation time. Queries request metadata and keep matching owner IDs with scores
of at least 0.3. An injected embedder receives an operation ID and the text.

#### Vector recovery

| Interruption | Recovery |
| --- | --- |
| Embedding fails before upsert | The worker receives an error and can retry the same operation ID. |
| A batch fails after some writes | Reconciliation reads current state under the guard and replaces or deletes the same vector IDs. |
| A lease has ended | Reconciliation refuses the call before asking for an embedding. |

Before enabling writes, the deployment must provide the owner deletion fence for
late remote commits and an embedding source that honors operation IDs.

## Crash and race table

| Step or interleaving | Durable at that point | Who finishes | What a retry sees | What a concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Crash after the job is enqueued `Initializing`, before the Firestore write | The job row | A worker, 300 s later: it reads the items, finds nothing changed, re-asserts derived state, settles | Same `Idempotency-Key`: the same job key (enqueue is idempotent), the write runs, `Activate`. No key: a new job and the write | The erase removes the job row with the tenant; nothing to do |
| Crash between the Firestore commit and `Activate` (the brief's "write committed, enqueue lost" row) | The write and the still-initializing job | A worker at `start + 300 s` reconciles from the committed state | The update is idempotent (same patch, same result; no-op writes are skipped); a keyed create returns the existing id; the job key is the same | Marker set after the commit: the erase deletes the document and the job; the job, if it runs first, is refused by `docstore.FencedRead` and holds (`ErrOwnerDeleting` is a hold, not a success) |
| Write committed, `ail:ver` bump lost (Redis down or crash before `_END`) | The write | Nobody; the page TTL (≤300 s) bounds staleness, as in Python (`action_items_cache.py:25-29`). The ticket left in the writers hash keeps the Developer cache busy: that fails closed, and Python has the same residue | A later write bumps the version | The erase path owns Redis cleanup; an orphan `ail:*` entry holds task text for at most the TTL (the version key holds no content) |
| Complete (route 10) racing delete (route 11) of one item | Firestore serialises the two transactions | — | Delete first: the completion's transaction reads no document and returns 404, writes nothing. Completion first: the delete removes the completed item. Python can instead answer 500 `Failed to update action item` when the delete lands between its validity read and its `update` (`routers/action_items.py:859-861`) | Either transaction is refused if the marker lands first |
| API update racing another writer's rewrite of the same item (conversation reprocessing retiring or replacing it) | Both commits, in Firestore's order | — | Fields merge: each transaction rereads the document and applies only its own fields, so the later commit wins field by field and neither is told, as in Python. The difference: if the rewrite soft-deleted the item (`deleted: true`, `database/action_items.py:1789-1796`), Go's update reads that inside its transaction and returns 404 without writing; Python has already passed its validity read and writes onto the retired row. Asserted by the emulator test `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`; its mutation (skip the in-transaction re-check) is recorded in `ORACLE.md` | — |
| Account deletion begins during a batch update (routes 1, 3) | Nothing, or the whole batch | — | The batch is one fenced transaction. The marker is its first read, so a marker written before the commit aborts it: `firestore_after` equals `given`, response is the shell's account-deleting gate response. Python applies each item separately and can leave a prefix written (`database/action_items.py:1674-1689`) | The same statement, from the other side |
| Account deletion begins during batch-delete of more than 499 ids (route 12) | Whole chunks only | The effects job covers the ids of the chunks that committed | A transaction holds at most 500 writes, so 10,000 ids cannot be one transaction. Each 499-chunk is fenced; the first chunk refused ends the request with the gate response. No chunk is ever half applied | Remaining documents are the erase's to delete |
| Crash between the acceptance mark and the copy (route 19) | `task_share:{token}:accepted` contains the caller | Nobody (Python: same, `routers/action_items.py:1182-1215` undoes only on an exception it survives) | 409 `You have already accepted this share` although nothing was copied. Go narrows the window (the mark is taken immediately before the transaction) but keeps the order: taking the mark after the copy would let two concurrent accepts both copy. Recorded as a known limit; the durable fix is an acceptance record written in the copy's transaction, which changes stored shape and is not proposed here | — |
| Two creates with the same `Idempotency-Key` in flight | One document | — | The key query runs inside the create transaction (`database/action_items.py:1439-1452`); Firestore aborts the second, its rerun finds the first and returns that id | — |
| Contention exhausts the transaction's attempts | Nothing | — | 503 `Service temporarily unavailable`, reason `contention`, as Python | — |
| Redis unavailable on the list path | — | — | Version read fails: the cache is bypassed, the read goes to Firestore (fail-open, as Python). The hot-client bucket fails open | — |

## Departures from Python

| Id | Python | Go | Why healthier | Oracle case |
| --- | --- | --- | --- | --- |
| D1 | Mutations rely on the HTTP deletion gate; store writes carry no deletion check (`database/action_items.py:1375-1379`) | Every write is inside `Store.Fenced`; for a deleting owner nothing is written and the handler passes `docstore.ErrOwnerDeleting` to the shell, which answers as its gate does | The check and the write are one atomic step | `d1-create-deleting-owner`, `d1-update-deleting-owner`, `d1-batch-update-deleting-owner`, `d1-batch-delete-deleting-owner` |
| D2 | Auto task sync runs on an executor after the response; vector, reminder, purge and follow-up calls are best-effort in-request and lost on failure (`routers/action_items.py:411-427`) | One `action_item_effects` job recorded before the write | Work survives a crash and is retried | `d2-create-effects-after-quiesce`, `d2-delete-effects-after-quiesce`, `d2-toggle-shared-completion-notifies-once` |
| D5 | — | No instance: no field of this collection is protected (see Protection above). Cases `plain-owner-get` and `enhanced-owner-get` pin that an owner at the enhanced level reads and writes the same plaintext | — | the two cases named |
| D7 | The embedding call for a vector upsert repeats on every client retry | Keyed by the job's operation | One charge per request identity | `d7-create-retry-embeds-once` |
| AI-1 | Validity is checked on one read and the write goes out separately (`routers/action_items.py:771-791,854-859,905-906`) | Check and write in one transaction; a retired or locked item is never written | Removes the write-onto-retired-row interleaving and the 500 on a racing delete | No single-request case can express an interleaving: emulator tests `TestAnUpdateRacingARetirementNeverWritesOntoTheRetiredItem`, `TestCompleteRacingDeleteLeavesNoDocumentAndNoError` |
| AI-2 | A batch update is N independent writes (`database/action_items.py:1674-1689`) | One transaction | No partial batch under deletion or crash | `d1-batch-update-deleting-owner` (`firestore_after` equals `given`) |
| AI-3 | Update, toggle and create answer from a re-read (`routers/action_items.py:402,803,864`) | Answer from the committed values | Two fewer reads per mutation, and the response is the state this request wrote, not a later writer's | every success case of routes 4, 9, 10, 16 (the bodies must equal Python's) |
| AI-4 | Batch-delete reports every requested id as deleted, existing or not, and its locked preflight is a separate read (`routers/action_items.py:936-949`) | Same response body (parity), but the locked check and the delete of a chunk share a transaction | A lock set between preflight and delete is honoured | `batch-delete-locked-refused`, `batch-delete-missing-ids-reported` |
| AI-5 | A share preview with no task to show is always the sender's name and an empty list | 404 `Share link expired or not found`, as for an expired link, when at least one of its tasks no longer exists or has a deleted source conversation. When every task is still stored but soft-deleted, hidden or locked, the empty list stays | A link whose tasks are gone reads as gone, both while a conversation delete is removing them and after | No corpus case: `TestASharedTaskWithADeletedSourceIsAnsweredAsOneThatDoesNotExist`, `TestASharedLinkStaysGoneWhileADeleteRemovesItsTasks` |
| AI-6 | A shared task with `conversation_id` `""` fails the preview and the accept with 503 (`database/conversation_markers.py`, `deleted_ids`) | The task has no source and is shown | One old row does not take down the whole link; `""` names no conversation that could be deleted | No corpus case: `TestASharedTaskWithADeletedSourceIsAnsweredAsOneThatDoesNotExist` |
| AI-7 | A share token Redis cannot answer for is reported as an expired link, 404 (`database/redis_db.py`, `get_task_share`) | 503 `Service temporarily unavailable` with a retry time | A link that still works is not declared gone | No corpus case: `TestAShareThatCannotBeReadIsNotReportedAsExpired` |
| AI-8 | A task completion that cannot be copied to its conversation is logged | Logged too, and the copy runs on its own deadline once the task is stored, also when the caller has left | The conversation does not keep showing a finished task as open | No corpus case: `TestACompletionReachesItsConversationAfterTheCallerLeaves` |

Considered and declined: **cursor pagination.** Python's `offset` slices a re-sorted prefix (`database/action_items.py:789-793`), so a concurrent insert ahead of the offset repeats or skips a row on the next page. A stable cursor needs a request field and a response field; released clients page with `offset += items.length` (comment at `database/action_items.py:682-684`) and ignore unknown fields, so an additive `cursor` would be dead until every client ships. The wire shape is unchanged in this draft. The sort key is a pure rule, so a cursor is a later addition that touches one function.

## Decision

Two shapes were sketched.

**A. Thin handlers over a document-shaped port.** Ports expose `Get`, `Put`, `Scan`; handlers compose them. Rejected: the transaction boundary would sit in the family (which may do no I/O and holds no transaction), so the validity check and the write could not share a transaction without leaking a `Tx` into the port.

**B. Decisions as rules, transactions in the adapter (chosen).** Each mutating port method takes a pure decision function from `rules` and runs it inside the fenced transaction: the adapter reads, calls the rule with values, performs what it decided, all in one transaction, bracketed by the ticket and the effects job. The family never sees a transaction; the adapter never decides.

```
internal/api/actionitems/
  rules/        Fields, Item, Draft, Change (domain types, no tags); Normalize, Project, CreateFields,
                PreparePatch, Update, Admit (missing/deleted/locked), Less + Rank + Paginate, ReminderFor,
                EffectsOf, IfNoneMatch, ClassifyClient, Receipt, DueBucket, JudgeShare, the body parsers
  unit.go       Unit(p Ports, cfg Config) (apix.Unit, error); the 19 apix.Route values with full Policy
  ports.go      the ports and the types they exchange
  decode.go     path, query, header and body decoding into FastAPI's 422 shapes
  read.go, write.go, share.go   handlers: decode → rules → port → encode
  wire.go       response structs with JSON tags
  etag.go       the entity tag over Python-canonical JSON
  reasons.go    closed Reason set and the responses of the known refusals
internal/adapters/actionitemstore/
  store.go      point reads, conversation gate
  list.go       bucketed bounded list, ids, pending sync, count
  write.go      commit (effects → ticket → fenced transaction), Create, Mutate, Delete
  ticket.go     writer ticket + version bump (Redis, Python's Lua)
  cache.go, shares.go                    Redis page cache and share tokens
  effects.go    the initializing → write → activate protocol over internal/queue
cmd/apid/mount_actionitems.go
```

`cmd/parityd/unit_action-items.go` is not written: `cmd/parityd` is not on `go-port/integration` yet.

Ports (each at most six methods, every context-taking method takes `apix.Call`): `Reader` (Get, GetMany, List, IDs, PendingSync, Count), `Conversations` (Conversation, ConversationItemIDs), `Writer` (Create, Mutate, Delete), `PageCache` (ListVersion, LoadPage, StorePage), `Shares` (PutShare, GetShare, AcceptShare, UndoAcceptShare, ReadGranted), `Search` (Search), `Directory` (DisplayName), `Throttle` (HotClient), `Links` (Check). The store rows cross the ports as `rules.Fields` (a map), because absent, null and present are three different stored states and a struct would merge two of them. `Search`, `Directory`, `Throttle` and `Links` have no adapter in this draft; `mount_actionitems.go` fills them with stand-ins that each name their request.

Goal and workstream links are validated before the write, outside its transaction, as Python's router does; Python's additional relationship check inside the create and update transactions (`TaskRelationshipConflictError`, `database/action_items.py`) is not ported (request `links-in-transaction.md`), and until a `Links` adapter exists a task that names a goal or workstream is refused with 503.

Requests filed with this note (each is a file under `requests/`): `docstore-tx-count.md` (count aggregation inside a fenced read; built by integration as `Tx.CountChildren` and in use), `docstore-scan-order.md` (a scan whose tie-break follows the last order direction, so Go uses the indexes Python already has), `share-grant-read.md` (a read of another tenant's documents authorised by a share record, for routes 18 and 19), `effects-job-family.md` (a family directory and workerd wiring for `action_item_effects`), `product-telemetry.md`, and, added while building: `links-in-transaction.md`, `task-search-index.md`, `display-name-directory.md`, `hot-client-ceiling.md`, `tenant-callback-capability.md`.

ETA: 14 hours of lane time for rules, adapter, handlers and the corpus halves; recording and the mutation run add 2 hours once the harness is on `go-port/integration`.
