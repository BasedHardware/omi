DESIGN: The nine folder routes become one Go API unit whose every mutation is a single fenced Firestore transaction that reads what it decides on, so a folder move can no longer be lost to, or lose, a concurrent finalization write, a folder delete or an account deletion.

Read at `origin/main` `e9e08bd04a0` (the brief's `325ade58b06` plus later commits; `git diff 325ade58b06 e9e08bd04a0` is empty for every Python file cited here). Lane `gp-19-folders`, unit `folders`. Staged draft: nothing here is mounted, merged or deployed.

## Python behaviour being replaced

Router `backend/routers/folders.py` (224 lines, 9 routes). Every route depends on `auth.get_current_user_uid` only (`routers/folders.py:33,59,78,87,113,133,150,179,208`), which runs the account-deletion HTTP gate (`utils/other/endpoints.py:305`). None has an entry in `backend/route_policy_manifest.yaml`; all nine are on `backend/route_policy_legacy_missing_routes.txt` (lines 23, 129-131, 279, 292, 374-376), so each policy is **first stated in Go**.

The routes call the module functions of `backend/database/folders.py` (`:498-575`), which build `FirestoreFolders(uid)` with no transaction and no `mutation_id`. Each method then takes its non-transactional branch. That is the serving behaviour; the transactional branches are listed under Subtract.

| # | Route | Python, in order |
| --- | --- | --- |
| 1 | `GET /v1/folders` | list ordered by `order` (`database/folders.py:140-158`); if the list is empty, create the system folders (`routers/folders.py:38-40`, `database/folders.py:316-343`); drop rows that fail `Folder` validation (`routers/folders.py:42-55`) |
| 2 | `POST /v1/folders` | list all, count non-system, refuse at 50 with `400` (`routers/folders.py:62-65`); query the highest `order`, write a new document with a random uuid4 id (`database/folders.py:164-192`) |
| 3 | `GET /v1/folders/{folder_id}` | one read; `404 Folder not found` (`routers/folders.py:80-83`) |
| 4 | `PATCH /v1/folders/{folder_id}` | drop nulls for `name`, `color`, `icon`, `order` (`routers/folders.py:94-96`); if anything is left, read, then update the fields, `updated_at` and `revision` (`database/folders.py:194-229`); read again and return (`routers/folders.py:103-106`) |
| 5 | `DELETE /v1/folders/{folder_id}` | read; `404`; `400 Cannot delete system folder`; with `move_to_folder_id`: `400` when it is the same folder, `404 Target folder not found` when absent (`routers/folders.py:116-127`); then pick the target (the given one, else the first `is_default` folder, else none), rewrite `folder_id` on member conversations in transactions of 450, recount the target, delete the folder (`database/folders.py:259-293`, `:483-495`) |
| 6 | `POST /v1/folders/reorder` | list; `422 {"message":"Unknown folder IDs","folder_ids":[…]}` (`routers/folders.py:135-138`); one batch that sets `order = index`, `updated_at`, `revision += 2` (`database/folders.py:295-314`) |
| 7 | `GET /v1/folders/{folder_id}/conversations` | read folder; `404`; query conversations `folder_id ==`, optionally `discarded == false`, `created_at` descending, offset, limit (`database/folders.py:345-357`); project, redact for list, drop rows that fail `Conversation` validation (`routers/folders.py:160-172`) |
| 8 | `PATCH /v1/conversations/{conversation_id}/folder` | render the conversation (`read_product` over `get_conversation`, `utils/conversations/layer.py:8-13`); `404` when absent, a recording, or deleted; `402` when locked; `404 Folder not found` for a non-empty unknown `folder_id` (`routers/folders.py:182-191`); read the conversation, update `folder_id` and `folder_user_set: true`, recount the old and the new folder (`database/folders.py:407-420`); render again and return it (`routers/folders.py:196-199`) |
| 9 | `POST /v1/folders/{folder_id}/conversations/bulk-move` | read folder; `404`; render each conversation one at a time with the same `404`/`402` checks (`routers/folders.py:211-221`); batch-read, update each in batches of 450, recount every affected folder (`database/folders.py:429-454`) |

Request models: `backend/models/folder.py:29-74`. Response models: `Folder` (`models/folder.py:6-26`), `FolderMutationResponse`, `BulkMoveConversationsResponse` (`:77-86`), `ConversationMutationResponse` and `Conversation` (`models/conversation.py`).

No flag decides any of this: the router reads no configuration. What I could not read: the production Firestore indexes as deployed, and how many stored folder documents have an old shape.

### Stored shapes

`users/{uid}/folders/{folder_id}`, written by `FolderEntity.model_dump()` (`database/ports/folders.py:13-27`, `database/folders.py:180-190`, `:331-340`):

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | copy of the document id; readers use the document id |
| `name` | string | wire requires 1 to 100 characters |
| `description` | string or null | wire allows up to 500 characters |
| `color`, `icon` | string | create defaults `#6B7280`, `📁` |
| `created_at`, `updated_at` | timestamp | |
| `order` | integer | list order; a document without it is not listed |
| `is_default`, `is_system` | boolean | |
| `category_mapping` | string or null | `work`, `personal`, `social` on system folders |
| `conversation_count` | integer | derived: member conversations with `discarded == false` |
| `revision` | integer | absent on old documents, read as 1 |

System folder ids are deterministic: uuid4-shaped bytes of `sha256("user:{uid}:system_folder:{category_mapping}")` (`database/document_ids.py:11-19`).

`users/{uid}/conversations/{conversation_id}`: this unit **writes** `folder_id` (string or null) and `folder_user_set` (boolean, true on a user move), and **reads** `folder_id`, `discarded`, `deleted`, `is_locked`, `recording`. Nothing else on the document is read to decide or written.

## Subtract: Python that is not ported

| Not ported | Evidence |
| --- | --- |
| `port_mutations` receipts, `mutation_id`, `expected_revision`, `RevisionConflict`, `MutationConflict` (`database/folders.py:54-91` and every `_atomic` branch) | reached only through `database/space_store.py:29,74`; `git grep -E "space_store\|SpaceStore" -- backend/routers backend/utils backend/main.py` is empty at `e9e08bd04a0`; the router calls pass neither argument |
| Cursor paging of the folder list (`database/folders.py:147-158`) | the routes call `.list().items` with no limit or cursor (`:499`) |
| `database/cells/adapters/folders.py` | a second store behind the same port; not imported by the router |
| `get_by_category_mapping`, `CATEGORY_TO_FOLDER_MAPPING`, `resolve_category_folder_id`, `update_folder_conversation_count` as a public call | used by the processing pipeline (`utils/conversations/process_conversation.py:3395-3414`, `:3574-3576`), which `docs/port-map.yaml:31` gives to the finalization family; frozen for this lane |
| Developer-API folder routes (`routers/developer.py:1364-1380`, `:2017-2057`) | another unit |

## Reads and Writes

Firestore only. No Redis key, bucket, queue or external call.

| Path | Read by | Written by |
| --- | --- | --- |
| `account_deletions/{uid}` | every transaction (the fence) | never |
| `users/{uid}/folders/{id}` | all routes | 1 (defaults), 2, 4, 5, 6, 8, 9 |
| `users/{uid}/conversations/{id}` (`folder_id`, `folder_user_set`, `discarded`, `deleted`, `is_locked`, `recording`) | 5, 8, 9 | 5 (`folder_id`), 8 and 9 (`folder_id`, `folder_user_set`) |
| the rendered conversation (routes 7 and 8) | through the `Views` port, owned by the future conversations unit | never |

## Cost per unit

N = folders the user has; M = member conversations of the deleted folder; K = ids in the request; F = distinct folders whose count changes. "render" is one full conversation hydration in Python (document, photos subcollection, transcript decode). Go adds one marker read per transaction (D1).

| Route | Python today | Go |
| --- | --- | --- |
| 1 list | N reads (min 1); first use: +1 read, 3 writes | 1 + N reads; first use: +1 + 1 reads, 3 writes |
| 2 create | N + 1 reads, 1 write | 1 + N reads, 1 write |
| 3 get | 1 read | 2 reads |
| 4 update | 2 reads, 1 write | 2 reads, 1 write |
| 5 delete | 1 to 2 + N + 2M reads, 1 count, M + 2 writes, in ⌈M/450⌉ + 2 commits | per page of 200: 1 + 2 + N + M reads, 1 count, M + 2 writes, one commit |
| 6 reorder | N reads, K writes | 1 + N reads, K writes |
| 7 folder conversations | 1 read + the list query | 1 + 1 reads + the `Views` port |
| 8 move | 2 renders, 2 reads, 2 counts, 3 writes in 3 commits | 2 `Views` renders; 1 + 3 reads, 2 counts, 3 writes in one commit |
| 9 bulk move | 1 read, K renders, K reads, F counts, K + F writes in ⌈K/450⌉ + F commits | 1 + 1 + K + F reads, F counts, K + F writes in one commit |

A count is one aggregation query, billed one read per 1000 matched index entries. Until `requests/docstore-count-children.md` lands the adapter counts by a projected scan (one read per member conversation), which is correct and more expensive on large folders; the cost table above is the design, and `ORACLE.md` records which one a run measured.

**The production number that would prove it:** Firestore document reads per request on route 9, from the Go store's read accounting divided by `omi_api_requests_total{unit="folders",route="/v1/folders/{folder_id}/conversations/bulk-move"}`, against Python's document-read counter for the same route; and, for correctness, the share of folders whose stored `conversation_count` differs from a recount, sampled before and after. Not fetched.

## Implicit state

| State | Where it hides in Python | Go |
| --- | --- | --- |
| System folders exist only after someone looked | a GET creates them (`routers/folders.py:39-40`); so does the pipeline (`process_conversation.py:3397-3399`). Nothing records that it happened; "the list was empty" is the trigger | Kept, and made a named step: rule `NeedsDefaults(listed)` and port `EnsureDefaults`, one fenced transaction that re-checks "no folder document exists" and creates the three documents with their deterministic ids. Owner: this unit and the pipeline, both idempotent on the ids. Moving it to sign-up would leave every existing account that has not opened the tab without folders, so it stays lazy |
| There is no default folder | `is_default` is `category_mapping == 'other'` (`database/folders.py:338`) and no system folder maps `other`, so only an old document can be the default | Named in rule `RehomeTarget`: none means member conversations get `folder_id: null` |
| `conversation_count` is right only if the recount ran after the write | write, then recount, in separate commits (`database/folders.py:413-419`, `:449-453`) | Written in the same transaction as the membership change: count at the transaction's snapshot plus this change |
| A listed folder has an `order` | `order_by('order')` silently omits a document without the field (`:145`), while get-by-id returns it | Same query; stated in the README rule and covered by an old-shape case |
| `revision` | absent means 1; a blind write adds 2, a write after a read of a stored revision adds 1 (`:95-101`, `:223`) | Rule `NextRevision`; Go always reads first, and reproduces the stored values Python produces |
| `folder_user_set` | finalization reads it to decide whether its own folder may replace the stored one (`database/conversations.py:1856-1862`) | This unit sets it on routes 8 and 9 only; the delete re-home does not (`database/folders.py:269`, `:493`), kept |
| Two code paths chosen by whether a transaction was passed | `if self.transaction is None` throughout `database/folders.py` | One path |
| Validation and write are separate reads | routes 5, 6, 8, 9 check, then write blind | The check and the write share a transaction |
| Server time and random ids | `datetime.now`, `uuid.uuid4` | `clock.Clock` in the handler; the id source is a constructor argument of the adapter |
| A conversation may point at a folder that no longer exists | readers tolerate it | Go never creates one (crash table); existing ones are left alone |
| Process-local caches, globals, background threads | none in this router | none |

## Crash and race table

Every mutation is one `docstore.Fenced` transaction: until it commits nothing is durable, and a retry sees the state before it. The table lists the interleavings.

| Step or race | Durable at that point | Who finishes | A retry sees | A concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Crash before any commit (all routes) | nothing | the client retries | the original state | nothing of this request |
| Crash after commit, before the response | the whole change | nobody: it is complete | 2: a second folder (no idempotency key in the Python contract, kept); 4, 6, 8, 9: the same end state; 5: `404`, the folder is gone | the committed change, which the erase removes |
| **Folder deleted while a conversation is moved into it** | the two transactions conflict on the folder document: the move reads it, the delete removes it | Firestore orders them | delete first: the move reads no folder, `404 Folder not found`, writes nothing. Move first: the delete's member scan includes the moved conversation and re-homes it | — |
| **Move racing finalization's folder assignment** | the move reads the conversation and writes `folder_id`, `folder_user_set` at the version it read (`UpdateAtVersion`) | whichever commits second re-reads | Go finalization commits first: the move's precondition fails, the transaction re-runs on the new row, the user's choice lands with every finalization field intact. The move commits first: `conversations.ApplyFinalization` sees a changed load token (`ErrChanged`), reloads, and its patch does not own `folder_id`. Python finalization: its save keeps a non-null stored `folder_id` and honours `folder_user_set` (`database/conversations.py:1845-1862`). The user's move wins in each order | — |
| **Bulk move partially applied** | cannot happen: at most 200 conversations, validated and written in one transaction (200 conversation writes + at most 201 folder writes is under Firestore's 500) | — | all moved or none | all or none |
| Bulk move of more than 200 ids | nothing | the client sends smaller requests | `422` | — |
| **Deleting a folder that holds conversations** | each transaction re-homes up to 200 members (`folder_id` becomes the target or null), lowers the source's count and raises the target's; the transaction that finds no member left to move deletes the folder | the same request, page by page; after a crash, a retried `DELETE` resumes from the members that remain | a folder that still exists with fewer members and true counts; never a deleted folder with members | re-homed pages committed so far; the next page is refused by the fence |
| A conversation moved into the folder between two delete pages | committed by the move | the next page's scan includes it | — | — |
| **Account deletion mid-move** | the marker is read in the move's transaction; if it appears before commit Firestore aborts and the re-run is refused | — | `ErrOwnerDeleting`, the shell's gate response, no write | either the whole move (which the erase then removes) or none of it; never a write after the erase passed |
| **Two devices creating the default folders** | both transactions read "no folders" and stage the same three ids with `Create` | Firestore commits one; the other re-runs, finds folders and writes nothing | one set of three | refused by the fence |
| Two concurrent creates at 49 custom folders | both read the same list | the second re-runs after the first commits (the scan conflicts) | `400` limit for the second; unique `order` | — |
| Reorder naming a folder deleted concurrently | the list and the writes share a transaction | — | `422 Unknown folder IDs`, nothing written | — |
| Update of a folder deleted concurrently | the read and the write share a transaction | — | `404 Folder not found`; the folder is not brought back | — |
| `Views` render fails after a committed move (route 8) | the move | nobody: the write is complete and idempotent | a retried `PATCH` re-applies the same values and renders again | — |
| A folder with more than 5,000 members is deleted | 25 pages re-homed and committed | the same `DELETE`, sent again | `503 Folder delete is still in progress. Retry the request.` (reason `delete_unfinished`), then success | pages committed so far |

Custody: this unit holds nothing for another actor. It never infers from an absent document that another writer will not commit; a missing conversation or folder is a `404` decided inside the transaction that would have written.

## Departures from Python

Shared: **D1** (contracts §11). Python gates these routes at authentication (`utils/other/endpoints.py:305`) and then writes with no check in the write; Go refuses in the write's own transaction. Case `folders-d1-move-while-deleting` (and one per mutating route): gate response, `firestore_after` unchanged.

| Id | Python | Go | Why it is healthier | Case |
| --- | --- | --- | --- | --- |
| F1 conditional move | Updates `folder_id` without a precondition after separate reads (`database/folders.py:407-420`); the pipeline's own assignment is also an unconditioned update (`process_conversation.py:3414`) | Reads conversation and folders, decides, and writes at the read version in one fenced transaction, counts included | The folder a user chose is never replaced by an older decision, and a count is never computed from a membership that changed underneath it. No difference in a sequential request | `folders-move-basic` (parity) plus the emulator test `TestMoveAndFinalizationWriteNeitherLosesTheOther` |
| F2 bounded atomic bulk move | Accepts any number of ids; commits in batches of 450, then recounts (`database/folders.py:429-454`) | At most 200 ids; `422` above; one transaction | No partially applied move; a bounded request (D9) | `folders-f2-bulk-over-limit` |
| F3 bulk move decides on the stored row | Renders every conversation in full to read three flags (`routers/folders.py:216-221`) | Reads the stored `recording`, `deleted`, `is_locked` in the transaction | K document reads in place of K hydrations; no content is decoded to move a pointer. A conversation whose content cannot be rendered is `404` in Python and movable in Go | `folders-f3-bulk-unrenderable` |
| F4 folder delete never leaves members behind | Re-homes the ids it scanned first, then deletes the folder (`database/folders.py:280-291`) | The delete commits only in a transaction that found no member left | No conversation points at a deleted folder | `folders-delete-with-contents` (parity) plus `TestDeleteAndMoveIntoTheFolderLeaveNoMemberBehind` |
| F5 reorder validated where it writes | Checks ids, then batch-updates (`routers/folders.py:135-140`) | One transaction | A concurrent delete yields `422`, not a failed batch. No sequential difference | `folders-reorder-unknown` (parity) plus `TestReorderOfAFolderDeletedMeanwhileIsRefused` |

Not a departure: `moved_count` (the number of ids in the request, as Python's non-transactional branch counts them), status codes, `detail` strings, the stored field names and the `revision` arithmetic.

**Policy first stated in Go** (no manifest entry): all nine routes. `Auth` `AuthFirebaseUser` and `AuthAdminKeyUID`; `Deletion` `GateEnforced`; `RateLimit` `NoRateLimit()` (the Python routes declare none); `Timeout` `TimeoutDefault`; `Surface` `SurfaceFirstPartyApp`; `DataDomain` `DomainConversations`; `MaxBodyBytes` 65536 on the five routes with a body, `BodyNone` on the four without.

## Decision

Two shapes were considered.

**A. Port the serving branches as they are**: blind updates, recount after the write, batches of 450. Smallest diff from Python, bit-for-bit parity including under races, and it keeps every row of the race table open.

**B. One fenced transaction per mutation (chosen)**, modelled on Python's own transactional branches (`_move_many`, `database/folders.py:456-480`; transactional `delete`, `:264-279`), which already exist but are not what the routes call. Parity holds for every sequential request; the differences are the five departures above, each a race Python loses.

Layout as built:

```
internal/api/folders/
  unit.go      Unit(p Ports) apix.Unit
  types.go     domain types, the refusals a port returns
  ports.go     Folders (6 methods), Membership (3), Views (2), Ports; each takes apix.Call
  handlers.go  Service: one rule or port call per step
  wire.go      wire structs, decode and encode, FastAPI-shaped 422
  routes.go    nine apix.Route values (apix.Typed) with their Policy
  reasons.go   closed reason set; status and detail of each refusal
  rules/       pure decisions and request validation, table-tested
internal/adapters/folderstore/
  store.go     New(docs, ids); stored struct with firestore tags; List, Get
  write.go     EnsureDefaults, Create, Update, Reorder
  move.go      Move, BulkMove
  delete.go    Delete (paged)
  count.go     member count (scan today; aggregation after the request lands)
  views.go     UnportedViews
```

Not created: `cmd/apid/mount_folders.go`, `cmd/parityd/unit_folders.go` (those binaries were not on `go-port/integration`; `requests/apix-and-registration.md` has their content).

Types: `Folder` (domain, defined in `rules` and aliased by the family so a rule and its caller cannot disagree). A stored document reaches a rule as the `map[string]any` Firestore returned, so "absent", "null" and "wrong type" stay distinct for old-shape documents. Decisions are closed types (`rules.MoveRefusal`, `rules.DeleteRefusal`).

Ports: a decision that must hold at commit is made inside the transaction. Each write port method takes the request value and returns a typed outcome (the result, or a refusal); the adapter reads the facts and calls the `rules` function for the decision. An adapter may import the family, so `internal/api/folders/rules` holds the one definition of each rule, used by the table tests and by the transaction. No function value crosses the port.

`Views` is the one port this unit cannot fill: the rendered conversation of routes 7 and 8 is the conversations unit's wire contract (hold projection, list redaction, per-row validation, decryption). `requests/conversation-views.md` asks for it. Until it exists `folderstore.UnportedViews` returns `folders.ErrViewsUnported`, which the unit serves as a `500` with the declared reason `views_unported`. Route 8 asks for the view before it writes (as Python renders before it writes), so it writes nothing while the view is missing. Routes 7 and 8 therefore fail their parity success cases, and that is the honest state.

The account-deletion response is the shell's: `403` with `account_deletion_in_progress` or `account_pending_deletion` (`utils/other/endpoints.py:126-134`), which is also what `docstore.ErrOwnerDeleting` from this unit's adapter becomes.

ETA: 9 hours for rules, adapter, handlers and emulator tests; the parity corpus needs the harness and `apix` from `origin/go-port/integration`, which did not exist when this note was written.
