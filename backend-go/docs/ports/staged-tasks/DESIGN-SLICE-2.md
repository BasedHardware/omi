# Staged tasks and Candidates: Slice 2 (mutations)

Rev 2 (2026-12-11): review polish G1–G4. Neutral wording in §3.4, §3.6 and §4; promote's 404 vs 409 in §5; what carries the Dream mark and the reminder job on a losing accept race in §3.8/§3.9; the workflow-mode parse in §6.

DESIGN: Port the ten remaining staged-task and Candidate mutation routes to the `staged-tasks` unit. Every write is a `docstore.Fenced` transaction whose read and write sets equal Python's, so Python and Go can serve the same account during rollout. Every derived effect is either written in the same transaction (the integration outbox row) or admitted as a durable queue job before the commit. Nothing runs in a goroutine after the response.

Lane `gp-31-staged-tasks`, unit `staged-tasks`. Python read at `BasedHardware/omi` `origin/main` `eac3c43b5b1de4b8f2b3f047804f960d047016b7`, and every `path:line` below is at that commit. Slice 1 (the eight read and retired routes in [DESIGN.md](DESIGN.md)) is at lane head `29a2d861b21`. Status: design only. Nothing here is implemented, registered or deployed.

## 1. The ten routes

All paths are under `backend/`. "Phase" is the order of mounting (§3.9).

| # | Route | Handler | Python call chain | Documents written | Phase |
| --- | --- | --- | --- | --- | --- |
| S1 | `POST /v1/staged-tasks` | `routers/staged_tasks.py:284-314` (body `:265-272`) | control read, synthetic row `compat-{sha256(identity)[:24]}`, `_materialize_historical_candidate` (`:177-194`) → `database/candidates.py:518-733` | Candidate, idempotency alias, pending claim | 2a |
| S2 | `DELETE /v1/staged-tasks` | `routers/staged_tasks.py:328-370` | control read, full compatibility scan (`:104-116`), reject each pending one (`:208-223` → `database/candidates.py:1124-1180`), full legacy scan (`:119-124`), materialize and reject unrepresented rows, retire each row (`:226-230` → `database/staged_tasks.py:161-167`) | Candidates (status), new Candidate, alias and claim per unrepresented row, legacy row deletes | 2a |
| S3 | `DELETE /v1/staged-tasks/{task_id}` | `routers/staged_tasks.py:373-398` | Candidate point read (`:197-205`): reject and retire evidence rows (`:233-235`). Otherwise legacy point read (`database/staged_tasks.py:131-141`), then materialize, reject and retire | as S2, for one item | 2a |
| S4 | `PATCH /v1/staged-tasks/batch-scores` | `routers/staged_tasks.py:401-431` (body `:275-281`, ≤500 entries) | per entry in order: Candidate point read, otherwise legacy point read and materialize, then `update_candidate_compatibility_score` (`database/candidates.py:743-785`). Not-found and conflict are skipped (`:421-428`); a generation mismatch is 409 (`:429-430`) | Candidate `compatibility`, plus Candidate, alias and claim per materialized row | 2a |
| C1 | `POST /v1/candidates` | `routers/candidates.py:172-188` (gate `:47-57`, errors `:60-67`) | `candidate_service.create_candidate` (`utils/task_intelligence/candidate_service.py:79-91`) → `database/candidates.py:518-733`; `after_write('candidates')` dream mark (`database/dream_dirty.py:32-62`) | Candidate, alias, pending claim; on coalesce, the claimed Candidate and possibly its accepted task (`database/candidates.py:656-717`) | 2a |
| C3 | `POST /v1/candidates/{candidate_id}/reject` | `routers/candidates.py:363-379` | `candidate_service.reject_candidate` (`candidate_service.py:493-506`) → `database/candidates.py:1124-1180` | Candidate status | 2a |
| C4 | `POST /v1/candidates/{candidate_id}/expire` | `routers/candidates.py:382-398` | `candidate_service.expire_candidate` (`candidate_service.py:509-522`) → `database/candidates.py:1124-1180` | Candidate status | 2a |
| S5 | `POST /v1/staged-tasks/promote` | `routers/staged_tasks.py:434-444` | control read, `load_projection` empty-marker cache (`database/staged_promote_cache.py:148-199`) around the projection (`routers/staged_tasks.py:151-174`), then S6 on the first item | as S6 | 2b |
| S6 | `POST /v1/staged-tasks/{task_id}/promote` | `routers/staged_tasks.py:447-467` | Candidate or legacy point read, materialize, `_accept_candidate` (`:238-262`) → `candidate_service.accept_candidate` (`candidate_service.py:403-490`) → `resolve_task_candidate` (`database/candidates.py:908-1121`); post-commit integration dispatch (`candidate_service.py:274-300`) and reminder sync (`:375-400`); read the task for the response (`routers/staged_tasks.py:259-262`); retire rows | Candidate, action item, integration outbox row, legacy row delete | 2b |
| C2 | `POST /v1/candidates/{candidate_id}/accept` | `routers/candidates.py:343-360` | `candidate_service.accept_candidate`: workstream branch (`candidate_service.py:414-439` → `database/workstreams.py:529`), link validation (`utils/task_intelligence/task_links.py:49-66`), `resolve_task_candidate`, optional summary link (`database/candidates.py:934-953,1057-1058`, `database/summary_task_links.py:38-47,92-122`), then the post-commit effects as S6 | as S6, plus the task update for mutation Candidates, the conversation summary row and the workstream records | 2c |

The ten routes have no `response_model` in two cases: S2 returns `{'status','deleted_count'}` (`routers/staged_tasks.py:370`) and S6 returns the stored action item as a raw dictionary (`:259-262,467`). Go reproduces both shapes from the recorded corpus.

## 2. Routes and writers that stay on Python

| Python | Where | Why |
| --- | --- | --- |
| `POST /v1/candidates/integrations/drain` | `routers/candidates.py:294-307` → `candidate_service.py:342-372` | It calls task-integration providers (OAuth, Wave 4 / U-08b). It also consumes the outbox rows that Go writes (§3.8). |
| `POST /v1/candidates/from-conversation` | `routers/candidates.py:310-331` → `utils/task_intelligence/summary_tasks.py` (`prepare_summary_task`) | It is the LLM and summary preparation path, which stays with the conversation extraction owner. |
| Outbox sweeper | `utils/task_intelligence/candidate_integration_sweeper.py:1-21,346` | It is the delivery side of the outbox: claim, provider call, completion. |
| Provider dispatch and lease protocol | `candidate_service.py:120-339`, `database/candidate_integration_outbox.py:189-610` | Go writes only the initial `pending` row. Every later state is written by Python. |
| Legacy promotion claim writers | `database/candidates.py:1183-1408` (`reconcile_migrated_candidate`, `claim_candidate_for_legacy_promotion`, `begin_candidate_legacy_promotion`) | `origin/main` has no production caller (`git grep` finds only `scripts/check_listen_epoch_writers.py:112-116`). Go never writes `candidate_resolution_claims`, but it honours stored claims (§3.3). |
| Task integrations (16 routes) and recommendations (8 routes) | other routers | Wave 4 / U-08b, unchanged from [DESIGN.md](DESIGN.md). |

## 3. Mixed-version write and effects contract

Rollout serves one account from both stacks at once, by route, by cohort or by retry. Each rule below is the condition under which either stack may run any route at any moment without corrupting the other's state.

### 3.1 Shared documents

All paths are `users/{uid}/…`. Go writes field names, Firestore value types and the presence or absence of each field exactly as Python does. An absent field and a stored null are different documents, and the corpus compares stored bytes.

| Collection / doc id | Python writer and shape | Go rule |
| --- | --- | --- |
| `candidates/{cand_…}` | Create: `CandidateRecord.model_dump(mode='python', exclude_none=True)` (`database/candidates.py:719`), so None fields are absent. Coalesce: patch of `capture_confidence`, `ownership_confidence`, `evidence_refs` (≤20, `:48,328-374`), `compatibility` and `task_change` (each `exclude_none` or an explicit null) (`:658-678`); the reminder replay patches `evidence_refs` only (`:646`). Score: `compatibility` as a **full** dump, so `metadata`/`category` are stored as null keys when unset (`:780-782`). Accept: `status`, `resolution_reason='accepted'`, `result_task_id`, `resolved_at`, `expires_at=null`, optional `creation_receipt` (`:1077-1086`). Reject/expire: `status`, `resolution_reason` (reason, or the status value), `resolved_at`, `expires_at=null` (`:1163-1171`). | Same field sets and the same null/absent distinction for each write. Enums are stored as their string values; confidences as doubles; `account_generation` and `relevance_score` as integers; times as Firestore timestamps in UTC. |
| `candidate_idempotency_aliases/{idem_…}` | `{candidate_id, request_hash, account_generation, created_at}` set on create, on the exact-retry path and on both coalesce paths (`:580-588,613-618,648,707,720`) | Same. The alias is overwritten on coalesce, so the latest request owns the mapping. Go keeps that. |
| `candidate_pending_claims/{pending_…}` | `{candidate_id, account_generation, semantic_version:'task-create.v1', last_seen_at}` (`:708-716,721-730`) | Same. |
| `candidate_resolution_claims/{candidate_id}` | Written only by the Python-only writers in §2 | Go reads it inside every resolution transaction and never writes it. |
| `action_items/{task_…}` | Accept/create: `_task_create_storage` (`:841-877`) through `FirestoreActionItems.stage_write` (`database/action_items.py:2167-2185`), so it passes through the write codec. Mutation accept: `_task_update_storage` (`:880-905`), also through the codec. Coalesce onto an accepted task: a direct `transaction.update`, **not** through the codec (`:693-706`). Optional `creation_receipt` (`:1061-1076`). | Through the action-items write codec (`actionitemstore`, which ports `database/action_item_codec.py`), except the coalesce patch, which is written raw as in Python. |
| `candidate_integration_outbox/{candidate_id}` | `{outbox_id, candidate_id, task_id, account_generation, status:'pending', policy_revision?, attempt_count:0, created_at, updated_at}`, set in the accept transaction for create Candidates only (`:1087-1106`) | Same document in the same transaction. Go writes no other outbox state. |
| `staged_tasks/{id}` | Deleted only: a point read, then an unconditional delete (`database/staged_tasks.py:161-167`) | A fenced transaction that reads and then deletes, so its results equal Python's: `false` when the row is missing, and a delete otherwise. |
| `conversations/{id}` `structured.action_items[i].target_task_id` | C2 summary link only (`database/summary_task_links.py:38-47`, `database/candidates.py:971-974,1057-1058`) | Phase 2c. The whole `structured` map is rewritten, as in Python. |
| `task_intelligence_control/state` | Read only; a missing document means generation 0 (`database/task_intelligence_control.py`, `database/candidates.py:175-180`) | Read inside every write transaction. |

### 3.2 Deterministic identities

Go must produce byte-identical IDs. Without them, a request that Python started and Go retries, or the reverse, creates a second Candidate or task, or is refused as an idempotency conflict.

| Identity | Python | Notes for Go |
| --- | --- | --- |
| Contract ID | `f'{prefix}_' + sha256('\x1f'.join(str(p) for p in parts))[:32]` (`database/candidates.py:105-107`) | `str(int)` for the generation; UTF-8 input. |
| Candidate | `cand` over `(uid, generation, idempotency_key)` (`:110-111`) | |
| Task | `task` over `(uid, generation, candidate_id)` (`:114-115`) | This ID is what makes promotion idempotent (§3.5). |
| Alias | `idem` over `(uid, generation, idempotency_key)` (`:535`) | |
| Request hash | `request` over `(uid, generation, json.dumps(canonical(model_dump)), sort_keys, (',',':'))` with `reminder_origin` dropped when null, `due` dropped when null, and `reminder_origin.extracted_at` removed (`:201-226`) | Hashes the **full** pydantic dump of the request arm, defaults included. Go builds it from a typed mirror of each `CandidateCreate` arm, never from the raw request body. |
| Pending claim | `pending` over `(uid, generation, semantic)`; `semantic` = `semantic` over `('task-create.v1', json)` of the normalized description, owner, due instant, recurrence and links, extended for reminder Candidates (`:237-283,312-325`) | Uses `normalize_action_item_description` (`database/action_items.py:813`). |
| Receipt | `receipt` over `(candidate_id, generation, status)` (`:978,1110,1154,1174`) | |
| Staged create row | `compat-` + `sha256(json.dumps(identity, sort_keys, (',',':')))[:24]`, where `identity.description` is stripped, `due_at` is `datetime.isoformat()` of the parsed value, and the key is `legacy-staged:{row_id}` (`routers/staged_tasks.py:181,287-300`) | `isoformat()` of the value as pydantic parsed it: the offset is kept and microseconds appear only when nonzero. |
| Legacy proposal | `proposal_from_legacy_staged` (`utils/task_intelligence/staged_migration.py:30-64`) | Evidence `external`/`legacy-staged-{id}`/`canonical`; `source_surface='legacy_staged'`; confidences 0.5. |

Every `json.dumps` above uses Python's defaults (`ensure_ascii=True`, Python float `repr`). Following the module ruling ([gateway-policy-shared-pyjson answer](../integration/answers/gateway-policy-shared-pyjson.md)), the unit keeps its own `json.dumps`-compatible encoder in its `rules` package, held to Python's bytes by vectors that Python records. The vectors cover non-ASCII, surrogate pairs, the float boundaries, naive and offset datetimes, and every `CandidateCreate` arm. See [request](requests/slice-2-integration.md).

### 3.3 Transaction boundaries (CAS)

Python's Firestore transactions are the only mutual exclusion between writers. Each Go write function runs as one `docstore.Fenced` transaction that reads **at least** Python's read set for the same operation, plus the deletion marker that `Fenced` adds. The two stacks then conflict on the same documents, and Firestore serializes them whichever language commits first.

| Operation | Python read set (in-transaction) | Write set | Python retry | Go |
| --- | --- | --- | --- | --- |
| Create / materialize | control, alias, aliased Candidate *or* own Candidate, pending claim, claimed Candidate, claimed accepted task (`:551-731`) | Candidate, alias, claim; on coalesce, the claimed Candidate and possibly the task | `run_with_transaction_contention_retry`, 5 attempts (`:733`, `database/firestore_transaction_retry.py:53`) | `FencedLimited(5)` |
| Score | control, Candidate (`:757-783`) | Candidate | SDK `@transactional` default | `Fenced` |
| Reject / expire | control, Candidate, resolution claim (`:1140-1178`) | Candidate | SDK default | `Fenced` |
| Accept (task) | control, Candidate, summary conversation (C2), resolution claim, task, goal/workstream links (`:923-1114`) | task, Candidate, outbox, summary conversation (C2) | 5 attempts, inside `fenced_action_item_commit` (`:1116-1117`) | `FencedLimited(5)` inside the action-item writer ticket (§3.7) |
| Retire legacy row | none (point read, then delete) | `staged_tasks/{id}` | none | `Fenced` read then delete |

The rules each transaction keeps are the Python ones:

- A generation mismatch against the control document refuses the operation (`:175-180`).
- A stored resolution claim that is `active` and either `mutation_started` or within its lease blocks reject, expire and accept (`:188-198,989-991,1160-1162`).
- A lapsed pending Candidate (`expires_at`, or `created_at + 2 days`, `:467-497`) refuses acceptance (`:987-988`) but **not** reject or expire.
- An accepted Candidate replays the stored receipt with `newly_resolved=false` (`:954-983`), and an equal terminal status replays for reject and expire (`:1150-1157`).

### 3.4 Deletion fencing

Every Go write in §3.3 runs in `docstore.Fenced` (`internal/platform/docstore/docstore.go:233-283`), whose first read is `account_deletions/{uid}`. A pending or in-progress deletion returns `ErrOwnerDeleting` and commits nothing. The marker is in the transaction's read set, so a marker written during the transaction aborts it and the retry sees the marker. Scans and point reads that only decide what to write (S2's two scans, S3/S4/S6's point reads, S5's projection) run in `docstore.FencedRead`, as Slice 1 does. Each write still re-reads its own documents inside its fenced transaction, so a decision built on a stale read never commits.

`ErrOwnerDeleting` in the middle of a multi-write route (S2, S4, S6) stops the loop. The response is the shared deletion refusal that the HTTP gate returns (`utils/other/endpoints.py:121-135`). Earlier commits in the same request stay, and the wipe removes them like any other owner data ([account-lifecycle wipe answer](../integration/answers/account-lifecycle-wipe-covers-go-intents.md)).

The request's `apix.Call` is the `live` guard. Go propagates the request context's cancellation into each transaction, and each transaction checks `live.Err()` before it commits.

### 3.5 Idempotent promote-to-action-item

These guarantees hold together, and each is enforced in Firestore, not in process memory:

1. **One Candidate per legacy row.** Materialization uses the key `legacy-staged:{row_id}` (`routers/staged_tasks.py:181`). The alias and the Candidate ID are both derived from that key, so concurrent or repeated materialization returns the same Candidate (`database/candidates.py:556-589`).
2. **One accept.** The accept transaction reads the Candidate and commits only from `pending`. A second accept, from Python or Go, aborts on contention and on retry reads `accepted`, then replays the stored `result_task_id` (`:954-983`).
3. **One task.** The task ID is `task_id_for_candidate` (§3.2). The transaction reads it first, and an existing task carrying the same `candidate_id` is not rewritten. A different `candidate_id` is a conflict (`:1018-1023`).
4. **One integration export.** The outbox doc ID is the Candidate ID, set only on the newly-resolved path, in the same commit (`:1087-1106`). Delivery is claimed and leased by Python (§3.8).
5. **One legacy cleanup.** Row retirement happens after the decision (`routers/staged_tasks.py:226-235,463-466`). Retiring an already-missing row is a no-op, so a retry after a crash completes cleanup without re-resolving.

S6's replay path (the Candidate is already accepted) performs no accept transaction and no effects admission (`routers/staged_tasks.py:241-242`). It reads the task through the `ActionItems` port (`internal/api/stagedtasks/ports.go`) and retires rows, exactly as Python does.

### 3.6 Batch-score partial failure

S4 keeps Python's per-entry semantics. It does not use one transaction for the batch.

- Entries run in request order, each as Python's two steps: a materialize transaction when needed, then a score transaction. Merging the two steps would change the stored `compatibility` shape (§3.1) and the crash outcomes.
- Not-found and conflict on the score step skip the entry. A generation mismatch returns 409 and stops; deletion stops with the deletion refusal; any other store error is a 5xx and stops.
- Entries before the stopping one stay committed, including Candidates that were materialized without a score. The score is an absolute value and materialization is idempotent, so a client that retries the whole batch converges to the same state from any prefix.
- Duplicate IDs in one batch are applied in order, and the last value wins, as in Python.
- Go validates every path or body ID as one document ID through `docstore.Doc`. Parity edge cases are handled per `SCA-8351`.

### 3.7 Cache and writer fences (Redis)

Python readers of these collections serve from three Redis caches. Go readers bypass them (Slice 1). Go writers must still keep Python readers correct while the two stacks run side by side. A rotation only after the commit leaves a stale-reader window, including after a crash, so Go uses Python's begin/finally/end protocol byte for byte.

| Fence | Python | Wraps | Go |
| --- | --- | --- | --- |
| Staged-promote empty marker | `staged-promote-empty:v1:version:{sha256(uid)}` + `:writers`. `_BEGIN_WRITE` before the write, then compatibility rotation, then `_END_WRITE` in `finally` (`database/staged_promote_cache.py:42-60,100-140`) | every Candidate write function (`invalidate_after_write`, `database/s5_candidates_cache.py:78-81`) and every staged-row delete (`invalidate_around_write`, `database/staged_tasks.py:161`) | Same Lua scripts, keys and TTLs. Begin before the transaction. Rotation and end run in a deferred block on a detached context bounded at 2 s, as `actionitemstore` does (`internal/adapters/actionitemstore/ticket.go`). An unconfirmed begin can only poison the hash, never publish. |
| Candidate compatibility version | `fsr:s5:candidates:version:{uid}` SET random EX 7d (`database/staged_promote_cache.py:72-97`, `database/s5_candidates_cache.py:66-75`) | inside the fence above, before end | Same. |
| Action-item writer ticket and list version | `external-action-items:v1:{sha256(uid)}` begin/finish around the accept commit (`database/action_item_fence.py:32-41`, `database/candidates.py:1116-1117`), then `ail:ver:{uid}` INCR+EXPIRE (`:1120`, `database/action_items_cache.py:106-122`) | the accept transaction (S6, C2) and the create-coalesce task patch | Reuse `actionitemstore`'s ticket and list-version code. The ticket nests inside the staged-promote fence, as Python's decorator order does (`database/candidates.py:908,1116`). |

S5 reads the empty marker. Go implements the reader side of `load_projection` (`database/staged_promote_cache.py:148-199`): the same `_READ_VERSION` script, key, TTL and the `OMI_STAGED_TASK_PROMOTE_EMPTY_CACHE_ENABLED` and `OMI_STAGED_PROMOTE_LONG_TTL_ENABLED` levers with Python's defaults. Without it, a polling client costs a full projection on every call (§4).

### 3.8 Durable effects

Python runs part of its acceptance work after the commit in the request thread and on an executor (`candidate_service.py:299`). Go runs none of it in-process after the response.

| Effect | Python | Go |
| --- | --- | --- |
| Task-integration export | Outbox row in the accept transaction; post-commit claim plus executor job (`candidate_service.py:274-300`); the client's drain call (`routers/candidates.py:294-307`) and the sweeper as recovery | Writes the same `pending` outbox row in the accept transaction and does nothing else. Delivery belongs to Python's drain route and sweeper, which already handle rows that were never claimed. The extra latency is an open decision ([request](requests/slice-2-effects.md)). |
| Reminder reconcile | Post-commit, in the request, not durable (`candidate_service.py:375-400,488-489`) | Admits an `action_item_effects` job (`internal/adapters/actionitemstore/effects.go`) with `ids=[task_id]` and the reminder effect only, as `Initializing` before the transaction, then `Activate` after the commit, or `CancelInitialization` when nothing committed. The handler is state-derived, so a job whose write never committed settles as a no-op after `EffectsSettleAfter` (300 s). **Losing race:** when a concurrent accept wins and the transaction returns the stored receipt (`newly_resolved=false`), Go still activates the job. Python reconciles on every receipt that names a task, replays included (`candidate_service.py:488-489`), and the state-derived handler makes the second reconcile a no-op. Go cancels only when the accept returns an error. If the replayed `result_task_id` differs from the admitted ID, Go cancels the admitted job and activates a job for the replayed ID. |
| Workstream association index | Post-commit `refresh_workstream_association_index` for workstream Candidates (`candidate_service.py:429-430`) | Phase 2c, via the workstreams unit's job. Not mounted before then. |
| Dream dirty mark | `@after_write('candidates')` wraps `database/candidates.create_candidate` (`database/candidates.py:518`, `database/dream_dirty.py:32-62`). It marks `[result.candidate_id]` after **every** call whose result is not `False` while the Dream mode is on: fresh create, exact-retry alias replay, both coalesce paths (the coalesced-into ID), and every materialization in S1–S4 and S6 (S5 through S6). It is synchronous, post-commit and best-effort. Accept, reject, expire and score do not mark. | Carried by the Dream-owned `Plan`/`Stage` port ([conversations-write answer](../integration/answers/conversations-write-dream-dirty-mark.md)) inside each create or materialize transaction, never by the reminder effects job. `Plan` runs before the first write of each attempt; `Stage` writes the dirty ref for the resulting Candidate ID in the same commit, on every path above, replays included. Outside the cohort the gate does no I/O. The mark is then durable with the Candidate write. |
| Queue-flow metrics | `stage_queue_rows(…, 'candidate_integration_outbox', 'in')`, published after commit (`utils/observability/queue_flow_transaction.py:15-55`) | Process counter after commit. It is not durable and needs no record. |

The admission order (job `Initializing` → fenced write → `Activate`) is `actionitemstore`'s protocol, reused unchanged. A crash at any point leaves either a job that a worker settles from stored state, or no write at all.

### 3.9 Rollout order and rollback

- **2a** (S1, S2, S3, S4, C1, C3, C4): Candidate and legacy-row writes only, with no task materialization and no effects job. Phase 2a has no reminder effects job, so the only derived effect is the Dream mark, staged in the Candidate transaction through the Dream port (§3.8). C3 and C4 never create a Candidate and can mount first. S1–S4 and C1 create or materialize Candidates, so they mount only when the Dream owner has delivered the port, as the conversations-write routes do.
- **2b** (S5, S6): staged-compatible Candidates only (task/create). Requires §3.7's action-item ticket, the reminder-only effects job and the goal/workstream link check inside the transaction ([action-items links-in-transaction request](../action-items/requests/links-in-transaction.md)).
- **2c** (C2): also requires the workstream resolver and the summary-link write in the same commit boundary. Until both exist in Go, C2 stays on Python. One route cannot be split by request body.

Rollback at any phase is routing only. Go writes Python's schema, so Python reads and continues anything Go wrote.

## 4. Cost per request

Firestore document reads (R) and writes (W). `m` is the deletion-marker read that `docstore` adds to each fenced read or transaction. Go runs every write inside `docstore.Fenced`, so `m` is 1 per fenced operation. Python figures come from the code paths and are not measured; the oracle records both.

Building blocks (Python): control read 1 R. Point read 1 R. **Mat** (fresh) 4 R + 3 W; via alias 3 R + 0 W; coalesce up to 6 R + 5 W. **Rej** 3 R + 1 W (equal status: 2 R). **Ret** 1 R + ≤1 W. **Score** 2 R + 1 W (conflict: 2 R). **Acc** (task/create, no links) 1 R outside + 4 R and 3 W inside. Each Candidate write function also costs 3 Redis calls (begin, rotate, end); accept adds 2 ticket calls and 1 pipeline.

| Route | Python | Go |
| --- | --- | --- |
| S1 staged create | 1 + Mat = 5 R, 3 W (replay 4 R, 0 W) | Python + 2m |
| S2 clear | `1 + C + L + 3p + 7u + La` R, `p + 4u + La` W, where C is all Candidates in the generation, L all legacy rows, La the active ones, p the pending staged Candidates, and u the active rows without a Candidate | Python + m·(2 + p + 2u + La); both scans in one `FencedRead` |
| S3 delete one | Candidate: 2 + Rej + k·Ret = 5 + k R, 1 + k W. Legacy: 11 R, 5 W. Unknown: 3 R | Python + m per fenced operation (≤ 4m + k·m) |
| S4 batch scores | 1 + Σ: Candidate 3 R 1 W; legacy 8 R 4 W; unknown 2 R. N ≤ 500 → at most 4,001 R, 2,000 W | Python + m·(1 + Σ fenced operations per entry) |
| S5 promote first | cache hit: 1 R. Miss: 1 + C + L, then S6 | Same with the marker reader (+m on a miss) |
| S6 promote one | Pending Candidate: 2 + Acc + k·Ret + 1 (response) ≈ 8 + k R, 3 + k W inline in the transaction path; post-commit in the request ≈ 4 R + 1 W (deletion check, claim, task read, reminder read); executor ≈ 4 R + 4 W plus one provider call. Legacy row: add 1 + Mat. Replay: 3 + k R, ≤ k W | The inline transaction path and m per fenced operation, plus 1 queue row (insert + activate). The reminder read moves to the job (≈ 1 R). The claim, the executor and the provider call happen once in Python's drain or sweeper, at the same cost as today. |
| C1 create | 1 + Mat = 5 R, 3 W (coalesce up to 7 R, 5 W) | Python + 2m; in the Dream cohort, the port's plan reads and staged writes move into the transaction |
| C2 accept | 1 + 1 + links (0–2 R) + 4–5 R in the transaction + 3–4 W + post-commit as S6 | Phase 2c; S6's shape plus links and summary |
| C3 reject, C4 expire | 1 + Rej = 4 R, 1 W (replay 3 R) | Python + 2m |

Paid calls: Go makes none inline. Provider exports stay one per newly accepted create Candidate, made by Python. Queue cost: one Postgres row per newly accepted Candidate.

The production check: `omi_firestore_reads_total` for the `candidates`, `staged_tasks` and `action_items` families, divided by 2xx requests per route over the same hour, Go cohort against Python cohort. Go must not exceed Python + m per fenced operation. For effects: accepted Candidates whose outbox row is absent must be 0. `action_item_effects` jobs still `Initializing` after 10 minutes must be 0. Not fetched; this lane has no production access.

## 5. Crash and race table

| Event | Required outcome (both stacks) |
| --- | --- |
| Double promote (two devices, a client retry, or S6 against C2) | Materialization converges on one Candidate (§3.5.1). One accept transaction commits `accepted` + task + outbox; the other aborts, retries, reads `accepted` and replays the same `task_id`. One task, one outbox row, and both responses name the same task. |
| Promote crosses versions (Python accept, Go retry, or the reverse) | Same as above. Relies on byte-identical IDs (§3.2) and identical read sets (§3.3). |
| Delete while promoting | The Candidate status CAS decides. If promote wins first, delete's reject sees `accepted`: 409 when its earlier read saw `pending`, otherwise skip and retire rows (`routers/staged_tasks.py:208-210,376-385`). If delete wins first, promote's status depends on what its earlier point read saw. If that read already saw `rejected`, promote returns 404 without an accept (`:239-240`). If it saw `pending` and the accept then conflicts on `rejected`, promote returns 409 (`:254-255`). The task exists only if accept committed. |
| Clear during migration or a concurrent create | The migration routes are inert or read-only (Slice 1). A Candidate created after S2's scan stays pending, as in Python. A stored resolution claim makes that reject a conflict: S2 returns 409, the committed prefix stays, and a retry continues from where it stopped. |
| Account deletion during S2, S4 or S6 | The next fenced transaction returns `ErrOwnerDeleting` and the route returns the deletion refusal. Nothing commits after the marker; the committed prefix is wiped with the account. An admitted effects job re-reads under the fence and settles as a no-op. |
| Partial batch score write | §3.6: the prefix is committed and a retry converges. |
| Crash after accept commit, before row retirement | Candidate evidence hides the row on reads (`routers/staged_tasks.py:159-168`). A retry finds `accepted`, replays and retires. |
| Crash after accept commit, before `Activate` | The job is `Initializing`. A worker settles it after 300 s from stored state, so the reminder reconciles. The outbox row was committed with the task, so delivery is unaffected. |
| Crash before commit | No Candidate change. The job settles as a no-op, or the request cancelled it. |
| Crash between Redis begin and end | The version stays `!busy`, so Python readers bypass the cache (fail closed); it is never stale. The next writer's end publishes a fresh version once no ticket remains. |
| Generation bump during any write | The control read inside the transaction refuses; 409 with Python's detail per route. |
| Lapsed pending Candidate at accept | 409 (`database/candidates.py:987-988`), mapped per route. Reject and expire still succeed. |
| Contention exhaustion | After 5 attempts, the status and body that Python's handler returns, as recorded by the oracle. |

## 6. Implicit state

- A missing control document means generation 0 (`database/candidates.py:175-180`).
- C1–C4's pre-check `_require_candidate_write_control` (`routers/candidates.py:47-57`) parses `TaskWorkflowMode(workflow_mode)` (`utils/task_intelligence/chat_first_eligibility.py:22`). That parse cannot raise there, because the loader treats a stored `workflow_mode` outside the enum as a malformed document. It falls back to the default control: mode `off`, generation 0 (`database/task_intelligence_control.py:27-34`). The write transaction parses the same document strictly (`database/candidates.py:175-178`), so an unknown stored mode raises there. Go matches both: the default control in the pre-check and a refusal inside the transaction, with the status that the oracle records.
- A pending Candidate without `expires_at` lapses at `created_at + 2 days` (`:479`). Lapsed Candidates stay stored (`:49-59`).
- A missing `completed` on a legacy row means active (`database/staged_tasks.py:114-128,131-141`).
- A task's missing `account_generation` reads as 0, which is accepted for any generation (`database/candidates.py:399-411,1031-1033`).
- An alias may point at a Candidate other than its own derived ID after a coalesce (`:647,657`).
- A Candidate without an outbox row (accepted before the outbox existed) is never backfilled by either stack.
- A terminal compatibility Candidate keeps suppressing its legacy rows until they are retired (Slice 1).

## 7. Parity plan

The oracle ([ORACLE.md](ORACLE.md)) records each route against the emulator with effects: stored documents, Redis keys, queue rows and operation counts. Required case classes:

- Every §1 route's success, replay and documented error.
- Each Candidate arm for C1.
- Materialize-then-score and materialize-then-reject paths.
- Cross-version sequences in which the recorder runs step one on Python and step two on Go against the same emulator, and the reverse: S1/C1 retry with the same key, double promote, and delete against promote.
- A deletion marker appearing mid-batch.

Mutation must kill changes to every §3.2 identity and to each §3.1 null/absent field.

## 8. Security review

SECURITY-FINDING: count=5 (redacted — see private tracker SCA-8351)

## 9. Requests

- [Slice 2 integration](requests/slice-2-integration.md): manifest, registration, Redis scripts, encoder vectors and cross-version recorder.
- [Slice 2 effects](requests/slice-2-effects.md): reminder-only effects admission and outbox delivery latency.
- Existing: [Captain request](requests/integration.md); [action-items links in transaction](../action-items/requests/links-in-transaction.md).
