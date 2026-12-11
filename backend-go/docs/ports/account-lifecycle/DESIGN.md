DESIGN: account deletion, erasure and cutover stay one Python-owned executor in Wave 4. Go gets three fence contracts it must satisfy before any user route serves, a fail-safe answer to `gp-22`'s cascade-flag question, and at most two read-only routes.

> **Rev 3 (2026-12-11).** Encodes the Pipeline goal owner's ruling on rev 2 `ee250520f934` (`SCA-8321`, comment
> `01a263c4-bb66-76d5-9477-7e19ad9917e6`, 2026-12-11T06:22Z; rev 2 ratification withheld):
> - **G1:** option (a) is selected (§2 G1, request). Still open: the one budgeted non-legacy cutover-state aggregation (not run by
>   this lane). §7 case 19 stays the serving gate for every tenant-principal auth class.
> - **G2:** the three contracts are ratified (§2 G2). New pre-R12-mount gate: §7 case 20 (runner `held` on the authoritative marker;
>   private context in `SCA-8351`).
> - **G3:** the Dream wipe prerequisite (`SCA-8351`) and the §7 case 6 emulator readback stay gating. New G3.2 crash recovery
>   (consumer dies after its external upsert, before the post-check), with that ordering in §7 case 16.
> - **`gp-22` slice 3:** the `noncascade_due_at` contract is accepted. §3 item 3 now states the scheduler invariant for every re-arm
>   and retry, with §7 case 21. R12 stays on Python until the updated L5 runner and C2 dispatcher are verified on all serving revisions.

# account-lifecycle: deletion, erasure, restore, cutover control

Lane `gp-28-account-lifecycle`, Wave 3, **design only**. This document contains no Go code and no Python change.
Every irreversible path in this unit is custody-gated. No slice is authorized until an independent custody
review and the Pipeline goal owner record `DESIGN: OK`.

- Python read at `origin/main` `a09850cd62db753029556299a53e7c46a9582b2a`. Every `path:line` below is at
  that commit, relative to `backend/` unless prefixed `backend-go/`.
- Branch base: `origin/go-port/integration` `cb8d679e2d48898016d15ca0f98250a8a696b72d` (Round 8).
- Production configuration was not read. The lane has no production access, so every lever value below is
  the source default.
- `SECURITY-FINDING: count=2 (redacted — see private tracker SCA-8351)`.
- **Rev 2** answers the custody review of `dfd41fa26436` (`REVISE BEFORE RATIFICATION`): B1 G1 scope is every tenant-principal auth
  class (§2 G1, §7 case 19, request); B2 rollback counts every `cascade: false` row (§3 item 8, case 18); B3 `finish_run` re-arms
  on a mid-run cascade upgrade (§3 items 2–3, case 17); B4 no Dream `Stage` carve-out from G3.1 (G2.2, G3.1, §3 item 5, case 6);
  plus the §3 item 7 reasoning and the G3 step 2 citation.

Naming: `docs/ports/README.md` already uses G1–G3 for the three auth-dependency fences (cutover, directory
plane, BYOK). This unit's **G1 is that README's G1**. This unit's G2 and G3 are new: the deletion fence and
the wipe order. The README's G2 (directory) and G3 (BYOK) are not answered here.

## 1. Inventory

### Routes (6)

| # | Route | Python | Caller and auth | Gate | What it does |
| --- | --- | --- | --- | --- | --- |
| L1 | `DELETE /v1/users/delete-account?grace=` body `{reason, reason_details, erase_now}` | `routers/account_deletion.py:52-73` → `services/users/account_deletion.py:808-908` | app, Firebase ID token via `get_current_user_uid_for_deletion_status` (`utils/other/endpoints.py:216-243`): no cutover, BYOK, device or registration side effects | applied by hand at `:62` with `allow_grace_erase_now=erase_now` (`endpoints.py:121-134`): a `pending_deletion` account passes only with `erase_now=true` | admission: writes the durable intent, cancels billing, revokes refresh tokens, and enqueues the wipe (immediate) or defers it (grace). Any exception → `500 "Could not delete account. Please try again."` |
| L2 | `GET /v1/users/deletion-status` | `routers/account_deletion.py:76-85` → `account_deletion.py:911-929` | app, same dependency | none (open to deleting accounts) | status, `wipe_at`, grace days, loss summary from held audio and processing backlog. Error → `503` |
| L3 | `POST /v1/users/restore-account` | `routers/account_deletion.py:88-102` → `account_deletion.py:932-945` | app, same dependency | none | cancels a `pending_deletion` marker while `wipe_due_at > now`. Not restorable → `409 {"code":"account_deletion_not_restorable","status":…}`. Error → `503` |
| L4 | `POST /v1/users/account-deletion-wipes/run` body `{job_id, [verification token]}` | `routers/users.py:375-482` | Cloud Tasks OIDC, audience `ACCOUNT_DELETION_TASKS_OIDC_AUDIENCE` or `ACCOUNT_DELETION_HANDLER_URL`, `email == invoker SA` (`utils/cloud_tasks.py:794-803`, `:747-781`) | n/a (no tenant principal) | **the sole wipe executor** (`routers/users.py:4-6`; startup refuses inline dispatch, `main.py:302`, `cloud_tasks.py:201-213`). Status codes drive the queue: `200` ack or drop, `409` locked or running, `500` retry |
| L5 | `POST /v1/conversations/deletion-batch-purges/run` body `{job_id, generation, kind}` | `routers/users.py:487-522` | Cloud Tasks OIDC, audience = handler URL (`cloud_tasks.py:806-811`) | n/a | runs one `batch_purge` (`batch_pipeline_conversation_purge_scans.run_job`) or one `erasure` obligation (`conversation_batch_purge_jobs.run_erasure_job`, `:673-734`) |
| L6 | `GET /v1/account/cutover/control` | `routers/account_cutover.py:19-52`, mounted by `app_roles.py:210` | app, `get_current_user_uid` (deletion gate applies; the cutover fence skips this path, `utils/account_cutover/access.py:29-37,111`) | enforced | read-only projection of `users/{uid}/account_cutover/state`; absent document → legacy; malformed → `503 {"code":"account_cutover_state_unavailable","retryable":true}` |

L2 and L3 are not in the cutover fence's reachable-prefix list (`access.py:29-37`). They stay reachable only because
their dependency never runs the cutover fence. The `'/v1/users/delete-account'` prefix at `:31` is redundant for the same
reason. A Go port must keep these three routes out of the cutover `Fence` by policy, not by prefix (§2 G1).

### Reconciler loops (2)

Both are Redis leader-lease singletons (`utils/other/fsr_leader_lease.py:488-496`), started at startup and then periodically.

| # | Loop | Python | Interval | What it does |
| --- | --- | --- | --- | --- |
| C1 | `reconcile_pending_deletion_wipes` | `main.py:333,338,371-416` → `services/users/account_deletion.py:987-1094` | `DELETION_WIPE_RECONCILE_INTERVAL_SECONDS`, default 300 s (`main.py:385-390`); `poll_delay(..., deletion=True)` | retries incomplete grace admissions (billing cancel and token revocation), claims due grace wipes, stale `pending` (>10 min), stale `running` or `retrying` (>45 min, `database/users.py:112`), `failed` past backoff (5 min doubling to 1 h, `database/account_deletion_policy.py:41-50`), already-gone `billing_failed`, retryable `blocked_operational_hold`, and legacy `deleting_auth`. **It only re-enqueues; it never executes** (`account_deletion.py:1078-1083`) |
| C2 | `reconcile_conversation_batch_purges` (+ `go_conversation_purge.reconcile`, late sweeps) | `main.py:357-363,419-473` → `utils/conversations/deletion_batch_purge.py:71-199` | `CONVERSATION_BATCH_PURGE_RECONCILE_INTERVAL_SECONDS`, default 60 s | sole dispatcher of `conversation_batch_purge_jobs` and `conversation_erasure_jobs` obligations to L5. It probes that the consumer serves the route (`cloud_tasks.py:338-361`), limits erasures to 6 per account per pass (`deletion_batch_purge.py:47`), and skips generations still in the queue |

### Not routes, but in scope

- `utils/other/endpoints.py:913-915` `delete_account(uid)`: a two-line Firebase Admin `delete_user` wrapper. **It is live, not dead**:
  its only caller is the wipe's `firebase_auth` step (`services/users/account_deletion.py:504-514`). See §6.
- `database/users.py:859-871` `cancel_user_deletion_wipe`: no production caller (only `testing/replay_harness/stages/privacy_scenarios.py:107`). See §6.

## 2. G1–G3: what must hold before any Go user route serves

### G1 — account cutover fence

Python: `_enforce_cutover_http_if_request` (`endpoints.py:246-261`) runs inside every `get_current_user_uid*` after the deletion gate.
It is **not limited to Firebase callers**. The dev API key, MCP key and MCP OAuth dependencies run the same fence after the deletion
gate (`dependencies.py:50-62` defines it; called at `:85`, `:120`, `:166`, `:302`), and the MCP server fences both its key and OAuth
principals (`utils/mcp_server/auth.py:55-78`; called at `:107`, `:176`, `:192`; a Request-free caller is evaluated as a mutating
`POST`). Go's twins are `AuthDevAPIKey`, `AuthMCPKey` and `AuthMCPOAuth` beside `AuthFirebaseUser`
(`backend-go/internal/platform/apix/admit.go:54`). The G1 scope is therefore **every auth class that carries a tenant principal**:
every class in `admit.go` except `AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`. This document calls that set the
*tenant-principal classes*.
It is a no-op unless `ACCOUNT_CUTOVER_ENFORCEMENT ∈ {1,true,on,yes}` (`config/account_cutover.py:16-17`, default `off`).

When it is on, `evaluate_account_cutover_access` (`access.py:91-232`) behaves as follows:

1. It exempts the prefixes at `:29-37`.
2. It may short-circuit on the Redis idle bit `cache:<base64("cutover-idle:{uid}")>` (TTL 60 s, `database/account_cutover.py:17`). The bit is fenced by
   `cutover-epoch:{uid}` / `cutover-writing:{uid}` Lua CAS (`:19-90`), and is used only when every platform floor is 0.
3. It reads `users/{uid}/account_cutover/state` (`:15-16,100-102,179`).
4. It refuses with these statuses:

| Condition | HTTP | WS | Body `detail.code` |
| --- | --- | --- | --- |
| Malformed record | 503 | 4006 | `account_cutover_state_unavailable`, `retryable:true` |
| Mutating and `account_generation > 0` and `X-Account-Generation` missing or different | 403 | 4006 | `account_generation_mismatch` |
| Platform floor > 0 and build below it (header `X-App-Build`, else `X-App-Version`) | 426 | 4006 | `force_upgrade_required` |
| `migrating` (mutating) or `new` (any) → `migration_maintenance`, except `rolled_back_stranded` | 403 | 4006 | `migration_maintenance`, `retryable:true` |
| `new` and mutating | 403 | 4006 | `legacy_plane_closed` |

Mutating means `POST`, `PUT`, `PATCH` or `DELETE`. WebSockets are always treated as mutating (`:276-283`).

**The empty cohort does not make this fence moot.** `AccountCutoverCoordinator.begin` defaults to `data_plane='cell'`, and the
cohort check applies only to `legacy` (`utils/account_cutover/coordinator.py:195-202`). An operator following
`docs/runbooks/account-cohort-cutover.md` can therefore create `migrating`/`migrated` records for any uid. The comment at
`config/account_cutover.py:20-22` is stale.

**Contract (blocks every `apid` route whose auth class is a tenant-principal class).** One of these must hold:

- **(a) Evidence-off.** For every revision that serves Python user, dev API, MCP or MCP OAuth routes, the rendered values show
  `ACCOUNT_CUTOVER_ENFORCEMENT` off. `apid` reads the same rendered key at startup and **refuses to mount any route whose auth class
  carries a tenant principal** (every class except `AuthNone`, `AuthInternalOIDC` and `AuthAdminKey`) when it is on. A flip to on
  therefore fails Go closed rather than silently weakening it. The check is by auth class, not by route list, so a new
  tenant-principal class is covered without an edit.
  **Selected by the Pipeline goal owner** (`SCA-8321`, 2026-12-11T06:22Z): the posted config snapshot supports the flag-off premise.
  Two items remain before any tenant-principal route serves:
  - **Evidence.** The one budgeted non-legacy cutover-state aggregation in
    [`requests/cutover-fence-evidence.md`](requests/cutover-fence-evidence.md) item (ii) completes the packet. It needs its own
    authorization and read-budget statement on the issue; this lane does not run it.
  - **Serving gate.** §7 case 19 (the `apid` startup refusal, tested for each tenant-principal auth class) passes. It stays the gate
    for every tenant-principal auth class, including classes added later.
- **(b) Ported** (not selected; kept as the specification if G1 is reopened). An adapter behind the captain's `Fence` port
  (`integration/answers/apix-auth-fences.md`) runs after the deletion gate and before the limiter, on **every route whose auth
  class is a tenant-principal class** (the same scope as (a); dev API key, MCP key and MCP OAuth callers included, with the MCP
  Request-free case evaluated as a mutating `POST` as Python does). It reproduces the table above, the HTTP/WS codes, the generation header rule, and the reachable set.
  The reachable set is expressed as **route policy** (a `Policy` field, closed type) so it cannot spread by prefix, and it never
  covers L1–L3 or L6. It may **not** reuse the Redis idle bit unless it implements the same epoch/writer CAS protocol. Without the
  protocol it reads Firestore every time (1 read per gated request).

Either way, the deletion gate runs before the cutover fence. A deleting account gets the deletion response, never a cutover response
(the order at `endpoints.py:361-362`).

Request: [`requests/cutover-fence-evidence.md`](requests/cutover-fence-evidence.md).

**Wipe × cutover invariant.** The wipe erases the legacy plane plus cells when the directory is configured (`account_deletion.py:527-530`).
It never reads the cutover record, and it deletes that record with the subtree (`users/{uid}/account_cutover/state`).
A `new` account (destination backend) would therefore be erased on legacy only. `new` is unreachable today:
`destination_backend_bound` stays false (`utils/account_cutover/ARCHITECTURE.md`), and `complete_to_new` requires it.
**Gate:** no destination backend is bound until the wipe has a destination-plane step with its own receipt.

### G2 — deletion marker, `docstore.Fenced`, and the shell gate

**One authority.** `account_deletions/{uid}`, field `wipe_status`, always on the customer data-plane client
(`database/account_deletion_marker.py:15-34`). Access is allowed only for `cancelled` and `billing_failed`. An absent marker allows.
A marker whose status is missing, empty, non-string or whitespace blocks, as `__invalid_account_deletion_status__`
(`account_deletion_policy.py:11-12,78-89`). Go's `docstore.Blocks` is the twin (`backend-go/internal/platform/docstore/fence.go:20-34`).
The two must change together: a parity case per status in §7 pins this.

**Statuses and who writes them** (every writer is `@cache_writer('deletion_marker_cache')`):

```
(absent) ─L1 grace─▶ pending_deletion ─C1 due / L1 erase_now─▶ pending|retrying
(absent|cancelled|billing_failed) ─L1 immediate─▶ pending
pending_deletion ─L3 (due_at>now, actions complete)─▶ cancelled            [access restored]
pending|retrying|failed|running|blocked_operational_hold|billing_failed ─L4 claim─▶ retrying ─L4 worker─▶ running
running ─▶ completed | failed | billing_failed (pre-Auth only) | blocked_operational_hold
failed|stale pending|stale running|stale retrying|already-gone billing_failed|deleting_auth ─C1 claim─▶ retrying (+ enqueue)
```

Writer citations, all in `database/` unless noted:

- `users.py:535-599`: intent.
- `account_deletion_grace.py:47-117`: grace intent.
- `:121-156`: promote to immediate.
- `:199-231`: restore.
- `users.py:1009-1137` and `:1141-1206`: claims.
- `:484-496`: running.
- `:639-660`: completed and failed.
- `:810-855`: billing_failed.

`completed` is terminal and **blocks forever**. It is not an allowed status, so no write can recreate an erased account.

**HTTP and WS responses (Go reproduces them exactly; the `apix` shell already does, `backend-go/docs/ports/apix/DESIGN.md` rows 100-102).**

| Marker | HTTP | WS |
| --- | --- | --- |
| `pending_deletion` | `403 {"detail":{"code":"account_pending_deletion","status":"pending_deletion","retryable":false}}` | close `4005` (`WS_AUTH_CODE_ACCOUNT_DELETION`, `endpoints.py:53`) |
| any other blocking status | `403 {"detail":{"code":"account_deletion_in_progress","status":<s>,"retryable":false}}` | same |
| unreadable | `503 {"detail":{"code":"account_deletion_state_unavailable","retryable":true}}` | close `1013` |
| erased-account privacy writer refusal (`database/batch_account_authority.py:34`) | `410 {"detail":"Account has been erased."}` (`main.py:123-125`) | — |

**Invariants Go must hold:**

- **G2.1 Every Go write to tenant data is inside `docstore.Fenced`.** The marker is read in the same transaction
  (`backend-go/internal/platform/docstore/docstore.go:233-281`), so a marker write that lands before commit aborts the transaction,
  and the retry refuses. The shell's early gate read is an exit, not the protection (`apix/DESIGN.md` §"Implicit state").
- **G2.2 Go writes nothing outside `users/{uid}` for a tenant without the same fence.** Top-level stores keyed by uid include
  `conversation_erasure_jobs`, `conversation_batch_purge_jobs`, `conversation_search_index_jobs`, and every top-level store a Go
  Dream `Stage` implementation writes (the `DirtyPlan.Stage` port, `backend-go/internal/adapters/conversationwritestore/store.go:23`).
  They are written only in the tenant's `Fenced` transaction. The fence stops new writes; it does not erase earlier ones. Python's
  wipe purges by uid only the stores it knows (§2 G3), so each of these stores is also bound by G3.1, with no exception for Dream.
- **G2.3 Go never writes `account_deletions/{uid}`** in Wave 4. Python readers cache the marker under a Redis writer-generation fence
  (`database/fsr_read_cache.py:217-224,339-376`; key root `fsr:s4:v2:["deletion_marker_cache",uid]`, `:generation` and `:writers`;
  30 s cap; found statuses cached only when `DELETION_MARKER_FOUND_CACHE` is on, `config/deletion_marker_found_cache.py`).
  A writer that skips `_BEGIN`/`_END` lets a Python reader serve a cached absent or `cancelled` result for up to 30 s after
  deletion starts. Every marker writer stays Python until a Go `cache_writer` twin exists with a cross-runtime test.
  The marker write must also rotate the owner privacy token. Python does this with `push_owner_privacy`. Go's `docstore` already
  treats `account_deletions` as a privacy root (`privacy_token.go:35`), but that alone does not satisfy G2.3.
- **G2.4 Go's gate reads Firestore every time** (no cache), so Go is never staler than Python. A Go route reachable by a deleting
  account (`GateOpen`) is limited to L1–L3 by `Mount` (`backend-go/internal/platform/apix/policy.go:116-121`).
- **G2.5 Token revocation is not the fence.** Python verifies ID tokens without `check_revoked` (`endpoints.py:157-214`), so a revoked
  token works until it expires (≤1 h). After L1, the marker is what refuses that token. Go's Firebase authenticator must not be
  assumed stronger or weaker: the marker gate is required on every tenant route.

**Ratified** (Pipeline goal owner, `SCA-8321`): the authoritative data-plane marker as the one authority, the transaction-time
`docstore.Fenced` read (G2.1), and Python-only marker writes (G2.3) are the contracts. One requirement follows before Go mounts R12:
§7 case 20 proves the Python erasure runner finishes `held` whenever the authoritative marker blocks, including when the runner's
default Firestore client points elsewhere. The private prerequisite is tracked on `SCA-8351`.

**Race windows (who wins):**

| Race | Python | Go |
| --- | --- | --- |
| Request passes the gate, then L1 commits the marker, then the handler writes | Write sites that read the marker in their transaction refuse; others land and are erased by the later wipe (the wipe starts only after the marker exists) | `Fenced` refuses (G2.1). Shell maps `ErrOwnerDeleting` by re-reading the marker; flux → `503` (`apix/pipeline.go:184-200`) |
| Write commits after the wipe's Firestore subtree delete | Fenced Python writers refuse (`completed`/`running` blocks). The wipe itself re-enumerates subcollections and is retryable | Impossible: `running`/`completed` block |
| L3 restore vs C1/L4 due claim | One Firestore transaction each on the same document; restore requires `pending_deletion` and `due_at > now` (`account_deletion_grace.py:199-219`); claims require due (`:234-265`, `users.py:1167-1169`). Exactly one wins | n/a (Python) |
| L1 grace vs concurrent L1 erase-now | `promote_grace_to_immediate` is transactional (`account_deletion_grace.py:121-145`); repeat intents join and never move a job backwards (`users.py:543-566`) | n/a |

### G3 — wipe order, ownership and idempotent resume

**Single executor.** Only L4 runs the wipe. Three mechanisms admit it:

1. **Redis run-lock** `sync_job_lock:account-deletion:{uid}`: 1800 s, or 180 s when the Go queue erase is armed
   (`database/sync_jobs.py:78,1170`; `database/go_queue_erase.py:25`). A Firestore heartbeat on `wipe_running_at` renews it
   every 60 s (`account_deletion.py:341-367`).
2. **Firestore task claim** to `retrying` (`users.py:1141-1206`). It is job-id-bound when the erase is armed.
3. **Legal-hold destructive gate** `legal_hold_deletion_gates/{uid}`, kind `account_deletion` (`database/legal_holds.py:388-404`).
   It is acquired before any irreversible step (`account_deletion.py:432-442`). A legal hold and the wipe have exactly one winner.

**Admission order (L1 / C1).** These steps run before the wipe:

1. Marker intent.
2. Stripe and Google Play cancellation (`:735-754`).
3. `revoke_refresh_tokens`.
4. Credential revocation (dev and MCP keys, OAuth; skipped when the Go queue erase is required, `:764-783`).
5. Enqueue (`:684-697`).

An enqueue failure marks the wipe `failed`, and C1 owns it from there (`:891-905`).

**Wipe order** (`services/users/account_deletion.py:432-557`). From step 3 on, every step heartbeats first and checks that the
lease was not lost. Steps 1–2 do not heartbeat first: they run back to back under one `current_operation`, right after the claim.
Every step is idempotent on retry. Any exception → `failed` (the reconciler backs off). `Required` steps block the Firestore wipe
because their IDs live in Firestore.

| # | Step (`current_operation`) | Store | Resume behaviour |
| --- | --- | --- | --- |
| 1 | `legal_hold_authority` | `legal_hold_deletion_gates/{uid}` | re-acquire with the same token `account-deletion:{uid}` |
| 2 | (still `legal_hold_authority`; no separate operation name) | `account_deletions/{uid}` → `running` (`account_deletion.py:435-454`) | unconditional merge (legacy) or, when armed, run-lock renewal then a job+claim-bound transaction |
| 3 | `billing_subscription` | Stripe, Google Play | re-reads provider state at the irreversible boundary; failure before Auth → `billing_failed` (access restored, `:607-625`) |
| 4 | `go_queue_erase` (armed only) | Go tenant queues via the authenticated barrier (`services/users/go_queue_erase.py`) | receipts on the marker (`database/go_queue_erase.py:19-30`); `ERASE_DEADLINE` 15 min |
| 5 | `agent_vm` | agent VM | provider-idempotent |
| 6 | `messaging_channels` | `MessagingStore().delete_account` | recursive delete |
| 7 | `api_credentials` | dev keys, MCP keys, OAuth credentials | list-then-delete |
| 8 | `firebase_auth` | Firebase Auth user | `USER_NOT_FOUND` tolerated; `wipe_auth_deleted_at` recorded (`users.py:525-532`). After this point a failure can never become `billing_failed` |
| 9 | `twilio_caller_ids` | Twilio | before Firestore, because `twilio_sid` lives there |
| 10 | `derived_data` (required) | Pinecone (conversation, transcript-chunk, memory, action-item, screen-activity vectors; all copies), recordings bucket, owner storage prefixes, frame pixels, canonical derived data (`:121-265`) | storage operational hold → `blocked_operational_hold` (parked; operator release, `account_deletion_policy.py:22-35`) |
| 11 | `cell_directory_purge` | cell planes (when the directory is configured) | idempotent purge |
| 12 | `lake_prefix_purge` | lake content | idempotent |
| 13 | `play_billing_records` | Play purchase records and account map | deletes only purchases whose cancellation was confirmed in this run |
| 14 | `firestore_user_data` | `purge_user_subtree` (`database/user_data_deletion.py:113-196`): batch owner stores, enrichment outbox, `rollout_cohorts/{uid}`, creator apps, every `users/{uid}` subcollection (including `account_cutover`, `deleted_conversations`), root doc (atomic authority write), speaker evidence, finalization jobs, keyed-notes attempts | enumerates live subcollections even when the root is gone; must return `status=ok` |
| 15 | `conversation_typesense_purge` | Typesense, filter by uid | raises on failure |
| 16 | `memory_maintenance_registry` | global inventory marker | delete |
| 17 | `lake_key_destroy` | lake keys (crypto-shred) | last, so every earlier retry can still read the keys |
| 18 | complete | `account_deletions/{uid}` → `completed` only when no provider cleanup is outstanding (`users.py:639-646`); then the gate finishes `completed` | `False` → retry |

**What Go adds to this order (contract on Go-written stores):**

- **G3.1** Any top-level store Go writes per tenant must be erased by uid in step 14, or must be self-erasing on a blocked marker.
  This rule decides who adds the purge. It has no carve-outs. Today it covers `conversation_search_index_jobs/{h}`
  (`conversations-write/requests/search-index-convergence.md`) and **every top-level store Go's Dream `Stage` writes** (G2.2).
  For the Dream stores, ratification of this design is contingent on the tracked private prerequisite `SCA-8351` item 1 being
  closed; this document makes no statement about the Python wipe's current coverage of them. The Pipeline goal owner kept this gate
  (`SCA-8321`): it closes on `SCA-8351` only with the emulator readback that §7 case 6 requires. Request:
  [`requests/wipe-covers-go-intents.md`](requests/wipe-covers-go-intents.md).
- **G3.2** A consumer of a Go-written intent that writes outside Firestore (Typesense, Pinecone, GCS) must check the marker **after** its
  external write. If the marker now blocks, it deletes what it wrote. The wipe starts only after the marker blocks, so
  check-after-write leaves no window in which the step-15 purge can run before a late upsert. Check-before-write alone leaves one.
- **G3.2 crash recovery: the consumer dies after its external upsert and before the post-check.** The intent document cannot carry
  the recovery: wipe step 14 may already have purged it, and step 15's uid purge may have run before the late upsert landed. So:
  1. **A durable delivery owns the retry.** The consumer is triggered by an at-least-once delivery that lives outside the tenant's
     Firestore stores (a Cloud Task, Pub/Sub message or equivalent queue message). It acknowledges the delivery only after the
     post-check and any delete succeed. A crash anywhere between taking the delivery and finishing the post-check leaves it un-acked,
     so it is redelivered. A poll-only consumer whose sole record of the work is the intent document does not satisfy G3.2.
  2. **The delivery carries the undo keys.** The payload holds `uid`, `conversation_id` and every external target the consumer may
     write, as deterministic keys derived from `(uid, conversation_id)` alone: Typesense collection and document id, Pinecone index,
     namespace and vector ids, GCS object names. They never come from a server-assigned id or from the intent document's contents.
     The consumer writes only targets named by those keys.
  3. **A retry checks before it writes.** A redelivered task first reads `account_deletions/{uid}` with `fresh=True`. If the marker
     blocks (including `completed`, which blocks forever, §2 G2), the retry deletes every target in the payload (not-found is
     success) and acks, without upserting and without needing the intent document. If the marker allows and the intent document is
     gone, it acks without writing. Otherwise it runs the normal path: write, then post-check.
  4. **No silent drop.** The queue redelivers until success for its whole retention and has no shorter max-attempt cutoff. A delivery
     that exhausts retention goes to a dead-letter destination that keeps the payload, and its handler runs item 3. A dead-lettered
     delivery alerts the consumer owner, because a dropped one can leave a late external write for an erased account.

  Because `completed` blocks forever, item 3 is correct however long after the wipe the retry runs. §7 case 16 pins the ordering.
- **G3.3** The Go queue erase (step 4) is the only Go participant in the wipe and stays a callee. Go never initiates, claims or completes
  an account wipe in Wave 4.

## 3. Answer to `gp-22-conversations-write` slice 3 (cascade flag)

Question (`backend-go/docs/ports/conversations-write/requests/erasure-runner-cascade-flag.md`; captain answer `Status: open`): Go's
`DELETE /v1/conversations/{id}` is always an accept, and the runner always cascades (`routers/conversations.py:2355-2379`). Python's
default is `cascade=false` (`:2163`), and Python only ever accepts cascade deletes (`:2197`).

**Answer: yes, with a field the old dispatcher cannot see.**

**Accepted** by the Pipeline goal owner (`SCA-8321`): the `noncascade_due_at` contract, the atomic false→true promotion (item 2),
the captured `cascade_revision` and re-arm (item 3), and the zero-row rollback guard after R12 is unmounted (item 8). The scheduler
invariant in item 3 holds for every re-arm and retry.

1. **Obligation fields.** Same document, `conversation_erasure_jobs/{sha256("erasure\0uid\0id")[:40]}` (`database/conversation_batch_purge_jobs.py:96-102`).
   - Cascade accept: the existing `accept_fields` plus `cascade: true`. Python's own accepts may keep omitting it: absent means `true`.
   - Non-cascade accept: `uid`, `conversation_id`, `accepted_at`, `audio_source_ids: []`, `cascade: false`, and
     **`noncascade_due_at`** instead of `due_at`.
   - Why `noncascade_due_at`: the current dispatcher selects with `due_at <= now` (`:180-196`), and Firestore omits documents without
     the field. A revision that predates the flag therefore never dispatches a non-cascade obligation, so a rollback cannot over-erase.
     `post_window_due_at` already uses this pattern (`:191`).
2. **Upgrade only, and never lost to a running run.** In its `Fenced` transaction, Go re-reads the obligation (already in `gp-22`'s
   step table).
   - Existing `cascade: true` or absent: Go keeps it (`due_at` stays). A `false` request never downgrades a `true` or legacy obligation.
   - Existing `false` with a `true` request: Go sets `cascade: true`, increments `cascade_revision`, sets `due_at = now`, and deletes
     `noncascade_due_at`. It does not touch `run_token` or the lease: a run in flight keeps running with the value it captured.
   - Same flag again: Go merges `accept_fields` as today.
   - Why this needs the runner change in item 3: `finish_run`'s `completed` branch re-arms only when `audio_source_ids` changed
     (`conversation_batch_purge_jobs.py:396-398`) and otherwise deletes the row (`:408`). An upgrade that lands while a
     `cascade: false` run holds the lease would be deleted with the row, and the conversation's memories, action items and audio
     would never be erased.
3. **Runner (Python owner).** These changes ship and are verified before Go mounts R12:
   - `begin_run` (`conversation_batch_purge_jobs.py:339`, where it writes `run_token`) also records the run's captured flag,
     `run_cascade` (the row's `cascade is not False`) and `run_cascade_revision` (the row's `cascade_revision`, absent = 0), in the
     same update.
   - `run_erasure_job` passes the captured `run_cascade` to `_delete_conversation_under_gate`.
   - `finish_run`'s `completed` branch, mirroring the `audio_source_ids` check at `:396-398`: when the persisted `cascade` or
     `cascade_revision` differs from the run's captured values, it re-arms (`release`, `due_at = now`, `last_outcome: 'rearmed'`,
     return `False`) instead of deleting the row. The next run captures `cascade: true` and erases the cascade set; the
     non-cascade work already done is a subset, so the rerun is idempotent.
   - `due_jobs` gains a `noncascade` query on `noncascade_due_at`, and C2 dispatches its results (the C2 dispatcher change).
     `_scheduled_at` (`:166-169`) returns `noncascade_due_at` for a `cascade: false` row, so `claim_dispatch` sees its due time.
   - **Scheduler invariant, for every write that schedules, re-arms or retries an erasure row.** The row's flag picks exactly one
     schedule field. A `cascade: false` row has **only** `noncascade_due_at`: never `due_at`, never both, never `post_window_due_at`.
     A cascade row (`true` or absent) has only `due_at`. Each writer sets the field for the row's flag at write time and deletes the
     other in the same update. In `conversation_batch_purge_jobs.py` that is:
     - the accept (`accept_fields`, `:113`);
     - `claim_dispatch`'s redrive and backoff (`:243`, `:246`, `:259`);
     - `defer` (`:291`);
     - `begin_run`'s lease-until reschedule (`:342`);
     - every `finish_run` branch: the `audio_source_ids` re-arm (`:398`, today a literal `'due_at': current`), the cascade re-arm
       above, `checkpointed` (`:412`), `busy` and `artifact_pending` (`:418`), and the `held` (1 h recheck) and `failed` redrives
       (`:421`).

     The false→true promotion (item 2) is the only move between the two fields, in one transaction: set `cascade: true`, increment
     `cascade_revision`, set `due_at`, delete `noncascade_due_at`. A schedule writer added later is bound by the same rule.
   - A test pins the invariant per writer (§7 case 21), and a static check pins that no code path writes `due_at` on a
     `cascade: false` row.
4. **Active account wipe.** No Go accept commits once the marker blocks (G2.1); the client gets the gate response.
   An obligation accepted before the marker meets the runner's projection fence and finishes `held` (`:711-716`), with a 1 h recheck (`:68,420`).
   §7 case 20 proves that fence reads the authoritative marker before Go mounts R12.
   - On restore (`cancelled`), it runs with its own `cascade` value.
   - On wipe completion, the tombstone is gone, so the runner finishes `no_tombstone` → completed, and the document is deleted (`:705-709,395-408`).
   - The wipe never waits on obligations. It erases a superset (§2 G3 steps 10, 14, 15), and it does not purge `conversation_erasure_jobs`
     itself; the runner's completion does. That stays true for `cascade: false`.
   - The runner's `erase` acquires the account gate (`explicit_memory_deletion`), which excludes the wipe's `account_deletion` gate.
     Whichever loses retries: the runner as `busy` 30 s, the wipe as `failed` with backoff.
5. **Dream dirty marks.** R12 writes none, in either runtime. Any Dream `Stage` Go performs elsewhere runs only in a `Fenced` commit (G2.2),
   so Go creates no Dream state for a blocked owner. That does not erase Dream state written before the marker, so **G3.1 applies to
   every top-level store Go's Dream `Stage` writes**, exactly as to any other Go-written per-tenant store: each is purged by uid in
   wipe step 14 or is self-erasing on a blocked marker, and §7 case 6 checks it. Ratification is contingent on the tracked private
   prerequisite `SCA-8351` item 1. The Dream pass must also tolerate refs to rows that no longer exist.
6. **Search-index intents.** The accept writes the `conversation_search_index_jobs` intent in the same commit, so a hidden row leaves
   search within the consumer's SLO, not at the runner's later erase. The consumer obeys G3.2, including its crash recovery, and
   runs delete-only for a `deleted` row.
   The wipe purges leftover intents by uid (G3.1).
7. **Paid locks.** Python's delete never calls `_get_valid_conversation_by_id` (`routers/conversations.py:2167-2176`), so a locked row is
   deletable and R12 never calls `Heal`. Separately, `Heal`'s own write (`conversations-write/requests/paid-lock-heal-port.md` item 3) must
   be a `Fenced` transaction, not only `external_write_fence`. `external_write_fence` does read `account_deletions/{uid}` and refuses
   every blocking status, `pending_deletion` included (`database/legal_holds.py:1033-1040`). The reason it is not enough is that its
   non-transactional path is a cached decision (`legal_hold_fence_cache`, `:1066-1078`): a cached allow can be stale when the marker
   lands, and nothing re-reads the marker at commit. `Fenced` reads the marker inside the write's own transaction, so it cannot be
   stale.
8. **Rollback.** Unmount Go R12 first; Python resumes accepting cascade deletes only. The runner may be rolled back only when
   **Go R12 is unmounted AND `count(conversation_erasure_jobs where cascade == false) == 0`**.
   - Why the count is over every `cascade: false` row, not only rows with a live `run_token`: `run_token` is written only in
     `begin_run` (`conversation_batch_purge_jobs.py:339`). A Cloud Task that C2 has already dispatched, or that Cloud Tasks is retrying,
     carries no `run_token` on the row until it is delivered. Delivered to an old runner, it calls `_delete_conversation_under_gate`
     with cascade always on (`routers/conversations.py:2372-2375`) and re-arms through the old `_schedule` (`:160-163` of
     `conversation_batch_purge_jobs.py`), which writes `due_at`. That erasure is irreversible. A row the old dispatcher cannot see is
     safe only if no task for it is already queued, and the row-count condition is the only check that covers both cases.
   - **Read budget**, stated on the issue before the run: one Firestore aggregation `count()` over `conversation_erasure_jobs` with
     `cascade == false` per check (1 read per 1000 index entries matched, at most a few reads), polled no more often than every
     5 min, for at most 24 h (≤ 288 checks).
   - **Readback**: the final count (`0`), the UTC read time, the tier used, and the revision list showing R12 unmounted, posted on the
     tracking issue before the runner rollback starts.
   - While the count is above zero, the new runner stays and drains the rows with their own flag; the rollback waits.

R12 stays on Python until the updated L5 runner (item 3) and the C2 dispatcher (`noncascade` query) are verified on **every
serving revision** of L5 and C2, and §7 cases 14–18, 20 and 21 pass.

## 4. Reads, writes, cost and implicit state

| State | Kind | Writer | Reader | TTL / bound |
| --- | --- | --- | --- | --- |
| `account_deletions/{uid}` | Firestore, data plane | L1, L3, L4, C1 (Python only, G2.3) | every gate (Python, Go), every fenced write, C1 status scans | none; `completed` persists |
| Redis `fsr:s4:v2:["deletion_marker_cache",uid]:{generation,writers,data:*}` | cache + writer fence | every marker writer | Python gate (`account_deletion_marker.py:37-71`) | 30 s data, generation 60 s |
| Redis `sync_job_lock:account-deletion:{uid}` | run-lock | L4 | L4 | 1800 s or 180 s |
| `legal_hold_deletion_gates/{uid}`, `legal_holds/{uid}` | Firestore | L4 (gate); admin (hold) | L1 admission, L4, erasure runner, `external_write_fence` | gate stale after 6 h (`legal_holds.py:49`) |
| `users/{uid}/**` | Firestore | product | product | erased at step 14 |
| `users/{uid}/account_cutover/state` | Firestore | operator coordinator (CAS) | L6, G1 fence, finalization and sync workers (`fence.py:90-93`) | erased at step 14 |
| Redis `cutover-epoch:{uid}`, `cutover-writing:{uid}`, `cache:<base64(cutover-idle:{uid})>` (`database/account_cutover.py:49-51`) | cache fence | coordinator, G1 fence | G1 fence | idle 60 s |
| `conversation_erasure_jobs/{h}`, `conversation_batch_purge_jobs/{h}` | Firestore obligations | conversation delete (Python; Go after slice 3) | C2, L5 | deleted on `completed` |
| `conversation_search_index_jobs/{h}` | Firestore intent | Go edits and accept (`gp-22`) | Python consumer (not yet built) | G3.1 |
| Cloud Tasks `ACCOUNT_DELETION_TASKS_QUEUE` | queue | L1, C1 | L4 | task id `account-delete-{sha256(job)[:32]}-{uuid}`: **no queue dedupe**; Firestore claim plus run-lock dedupe (`cloud_tasks.py:673-698`) |
| Cloud Tasks conversation-erasure queue | queue | C2 | L5 | named per `(job, generation)`; probe skips pending generations |
| PostHog `omi-service:account-deletion` | telemetry | L4 | — | person profile disabled (`account_deletion.py:307-332`) |

**Cost (Python today, from code; no production readback).**

- **C1 per pass:** one equality stream per status in `failed`, `billing_failed`, `pending_deletion`, `pending`, `running`, `deleting_auth`,
  `retrying` and `blocked_operational_hold` (`users.py:874-1005`), plus one claim transaction per candidate. That is ≈ the number of
  non-`completed` markers × 288 passes/day. It is unbounded by `limit` for `failed` and `pending`, which are over-fetched by design.
- **C2:** up to 3 indexed queries per 60 s, plus one probe HTTP call per pass with due work.
- **Gate:** 1 marker read per request (Go, uncached), against Python's 0–1.

**Go in Wave 4 adds:** L2 and L6 (if ported, §6) at 1 marker read + 1–3 document reads per request. G1(b) adds 1 cutover document read
per gated request. G1(a), the selected option, adds 0.

## 5. Crash, race and partial-failure matrix

"Durable" means committed before the crash. "Finisher" is the component that completes the work.

| Point | Durable | Finisher | Retry sees | Concurrent writes / login |
| --- | --- | --- | --- | --- |
| L1 after intent, before billing | marker `pending` or `pending_deletion` | immediate: C1 after 10 min stale (`users.py:941-948`); grace: C1 retries actions (`account_deletion.py:1020-1035`), and restore runs them first (`:937-939`) | L1 joins the intent (`users.py:543-566`) | blocked by the marker; L2/L3 open |
| L1 after billing, before enqueue | marker + cancelled billing | C1 | join; no second cancel needed (the wipe re-reads billing anyway) | blocked |
| Enqueue fails | marker `failed` | C1 after backoff | — | blocked |
| L4 duplicate delivery | — | first holder of the run-lock | `409 locked` → queue retry | — |
| L4 crash after claim (`retrying`), before `running` | `retrying` | next delivery (claim accepts `retrying`), else C1 after 45 min | `claimed` | blocked |
| L4 crash mid-step (any of 1–17) | marker `running`; gate `running` | C1 after `running` is 45 min stale → `retrying` → enqueue; every step re-runs idempotently | Firebase not-found tolerated; vector, storage and Firestore deletes repeat | blocked; Auth may already be gone (no login possible) |
| HTTP cancelled while the wipe thread runs | run-lock kept until TTL (`users.py:476-479`); worker shielded (`account_deletion.py:399-400`) | the shielded worker | `409 locked` | — |
| Redis down | heartbeat keeps the Firestore freshness fence (`:356-363`) | lease outcome decided by the next renewal | — | gate falls back to Firestore |
| Billing failure before Auth deletion | `billing_failed` (access restored) | user, or C1 for already-gone errors only | — | **allowed** (by design) |
| Storage operational hold | `blocked_operational_hold`; gate `failed` | operator release or retry flag | `not_actionable` until released | blocked |
| Step 18 completion returns False | `running` | C1 | completes later | blocked |
| Gate finalization fails after success | marker `completed`; gate `running` (fails closed for holds) | operator; outcome `False` | `completed` → ack | blocked forever |
| L3 restore races the due claim | one transaction wins | — | loser gets `window_expired` (409) or `not_actionable` | — |
| C1 overlaps itself or another replica | leader lease + transactional claim | one claimant | `None` → skipped | — |
| Login during deletion | — | — | Firebase sign-in still works before step 8 (grace keeps Auth on purpose); every tenant route answers the gate response; L2/L3 answer | — |
| Go write in flight when the marker lands | nothing | — | `Fenced` aborts and retries → `ErrOwnerDeleting` → gate response | — |
| Erasure obligation during wipe | obligation `held` | runner after restore, or `no_tombstone` after wipe | — | — |

## 6. Departures and subtract list

**Wave 4 placement.**

| Item | Wave 4 | Why |
| --- | --- | --- |
| L1 delete-account, L3 restore | **Python** | marker writers (G2.3), billing and Firebase side effects, single admission authority |
| L4 wipe, L5 purge runner, C1, C2 | **Python** | sole executor (`routers/users.py:4-6`); 17 provider steps with Python-only clients; legal-hold gate; the Go queue erase is already a callee |
| L2 deletion-status | Go candidate (read-only, `GateOpen`, `DataDomain: auth`) | needs read ports for the held-audio summary and processing backlog owned by other units; until then Python |
| L6 cutover control | Go candidate (read-only) | shares the cutover record reader with G1(b). G1(a) is selected, so L6 stays Python in Wave 4 unless G1 is reopened |
| `endpoints.py:913-915 delete_account` | **stays** | see below |

**Subtract list (each item needs its own PR in `BasedHardware/omi`; none is done here):**

1. `database/users.py:859-871 cancel_user_deletion_wipe`: no production caller (`git grep` at the pinned SHA finds only
   `testing/replay_harness/stages/privacy_scenarios.py:107`). It is an unconditional, non-transactional write of an
   access-restoring status. Delete it, and move the replay scenario to `restore_user_deletion`.
2. `utils/other/endpoints.py:913-915 delete_account`. **The premise that it is dead is wrong:** it is the wipe's Firebase Auth step
   (`services/users/account_deletion.py:507`). It stays until the wipe executor itself moves. At that move, the executor calls the
   Firebase Admin `DeleteUser` directly with the same not-found tolerance (`:508-513`), and the wrapper is deleted with the test mocks
   that reference it (15 references in `tests/services/users/test_account_deletion.py`). It has no HTTP surface and never had a route.
3. `routers/account_deletion.py` prefix entry `'/v1/users/delete-account'` in `access.py:31`. It is unreachable, because L1's dependency
   never runs the cutover fence. Remove it when G1(b) moves reachability into route policy.
4. Stale comments: `database/users.py:887-897` and `:1016,1046` say the caller verifies that the Firebase user is gone before recovering
   `deleting_auth`. C1 deliberately does not (`account_deletion.py:1040-1045`). Also `config/account_cutover.py:20-22` (cohort; see G1).
5. `deleting_auth` legacy state: kept as long as any marker holds it. Subtraction requires a read-only count of
   `account_deletions where wipe_status == 'deleting_auth'` equal to 0 (Firestore read budget stated on the issue first).

**Departures.** None in Wave 4: no Go route in this unit changes an observable Python response. If L2/L6 are ported, they reproduce the
bodies and statuses in §1.

## 7. Verification and cutover gate plan

No code slice in this unit is authorized until these pass on the Firestore emulator plus fakes for Redis, Cloud Tasks, Firebase Auth
and providers. Each case name is a parity or emulator case; "both" means the Python and Go gates give identical responses.

**Deletion fence (G2), both runtimes:**

1. `al-gate-status-<s>` for each of `absent`, `cancelled`, `billing_failed`, `pending_deletion`, `pending`, `retrying`, `running`,
   `failed`, `completed`, `blocked_operational_hold`, `deleting_auth`, `""`, `"  cancelled  "`, `42`, and missing field: identical
   status code and body (pins `Blocks` ↔ `account_deletion_blocks_access`).
2. `al-gate-unreadable`: marker read fails → `503` / WS `1013`.
3. `al-fenced-marker-lands-mid-tx`: inject the marker write between the Go transaction read and commit → abort, retry, `403`, and no
   document in `firestore_after`. Repeat for each top-level store in G2.2.
4. `al-python-cache-vs-go-writer`: a fixture asserts that Go has no writer of `account_deletions` (static `archcheck`), so G2.3 holds by
   construction.
5. `al-gateopen-scope`: `Mount` refuses `GateOpen` outside `DataDomain: auth`. Only L1–L3 declare it.

**Wipe (G3), Python executor, fault injection after every step 1–18:**

6. `al-wipe-crash-at-<step>`: kill the worker after each step. C1 reclaims after the stale window, and the rerun completes. The final
   state has the marker `completed`, the gate `completed`, no document under `users/{uid}`, no uid-keyed document in any top-level store
   in G3 step 14, plus `conversation_search_index_jobs` and every top-level store Go's Dream `Stage` writes (G3.1, G2.2), and no
   Typesense or Pinecone doc for the uid. The emulator readback of this case for the Dream `Stage` stores is what closes the
   `SCA-8351` prerequisite (G3.1); the readback is posted there, not here.
7. `al-wipe-duplicate-delivery`: two concurrent L4 deliveries → exactly one runs the steps (`409 locked` for the other).
8. `al-wipe-vs-legal-hold`: a hold placed concurrently with gate acquisition → exactly one winner. A held account is never erased.
9. `al-wipe-billing-fail-preauth` → `billing_failed`, access restored. `al-wipe-fail-postauth` → `failed`, still blocked.
10. `al-restore-vs-due-claim`: restore and claim race at `due_at ± ε` → exactly one outcome. A `cancelled` marker never reaches `running`.
11. `al-c1-overlap`: two C1 passes plus one L4 delivery → one enqueue per stale marker.

**Conversation erasure × account wipe (§3):**

12. `al-erasure-held-during-grace`: accept → mark `pending_deletion` → the runner finishes `held`. Restore → the runner erases with the
    obligation's `cascade` value. For `cascade:false`, memories, action items and audio survive.
13. `al-erasure-after-wipe`: the obligation is processed after the wipe → `no_tombstone`, and the document is deleted.
14. `al-noncascade-old-dispatcher`: a pre-flag dispatcher (fixture pinned at the current `due_jobs`) over a `cascade:false` row →
    0 dispatched.
15. `al-cascade-upgrade-only`: false→true upgrades. true→false and absent→false leave `cascade` true.
16. `al-search-intent-check-after-write`, for each external target the consumer writes (Typesense, Pinecone, GCS):
    - Consumer upsert, then the marker lands, then the consumer post-check → the doc is removed. The reverse order makes no upsert.
    - `…-crash-before-postcheck` (G3.2 crash recovery), in this exact order:
      1. the consumer takes delivery D (payload: `uid`, `conversation_id`, deterministic external keys) and reads the intent;
      2. the marker lands;
      3. the wipe runs through step 14 (the intent document is purged) and step 15 (the uid purge finds nothing yet);
      4. the consumer upserts external target K;
      5. the consumer crashes before the post-check, leaving D un-acked;
      6. the wipe completes and the marker is `completed`;
      7. D is redelivered → the retry reads the marker, which blocks → it deletes K from the payload keys and acks, without upserting.

      Final state: no Typesense, Pinecone or GCS object for the uid, no intent document, and no upsert by the retry. Variants:
      redelivery while the marker is still `running` (same outcome); D exhausts its retries and the dead-letter handler runs the
      same delete. Control: a fixture consumer that derives its targets from the intent document leaves K in place, which shows the
      payload keys are load-bearing.
17. `al-cascade-upgrade-mid-run`: a `cascade:false` run begins (captures `run_cascade=false`), Go upgrades the row to `cascade:true`
    before `finish_run(completed)` → `finish_run` returns `False`, the row survives re-armed with `due_at` and without
    `noncascade_due_at`, and the next run erases memories, action items and audio. Without the upgrade, `finish_run(completed)`
    deletes the row as today.
18. `al-noncascade-rollback-queued-task`: a `cascade:false` row is dispatched (Cloud Task queued, no `run_token` on the row), then
    the runner is rolled back to the pre-flag revision → the rollback precondition check reports `count(cascade == false) = 1` and
    refuses. Control: with the precondition bypassed in the fixture, the queued task delivered to the old runner cascade-erases,
    which shows the guard is load-bearing.

**Cutover (G1):**

19. **The serving gate for every tenant-principal auth class.** (a) is selected (`SCA-8321`), so this case is: the evidence of (a)
    is filed (request items (i) and (ii)), plus an `apid` startup test that, with `ACCOUNT_CUTOVER_ENFORCEMENT=on`, refuses to
    mount a route of **each** tenant-principal auth class (`AuthFirebaseUser`, `AuthDevAPIKey`, `AuthMCPKey`, `AuthMCPOAuth` and
    every other class except `AuthNone`, `AuthInternalOIDC`, `AuthAdminKey`) and still mounts those three. Only if G1 is reopened
    for (b): one parity case per row of the G1 table (HTTP and WS) for each of the Firebase, dev API key, MCP key and MCP OAuth
    callers, plus `al-cutover-after-deletion-gate` (a deleting account in `migrating` gets the deletion response).

**Before Go mounts R12 (Pipeline goal owner, `SCA-8321`):**

20. `al-erasure-held-authoritative-marker`: for each blocking status in case 1, the Python erasure runner (`run_erasure_job`)
    finishes `held` and erases nothing when the authoritative data-plane marker (`account_deletions/{uid}`, §2 G2) blocks, including
    when the runner's default Firestore client points elsewhere. Context is private: see `SCA-8351`.
21. `al-noncascade-scheduler-invariant`: for every schedule writer listed in §3 item 3, applied to a `cascade:false` row, the row
    afterwards has `noncascade_due_at` and neither `due_at` nor `post_window_due_at`; applied to a cascade row, it has `due_at` and no
    `noncascade_due_at`. The false→true promotion moves the row from one to the other in a single transaction. Run over the updated
    L5 runner and C2 dispatcher.

**Ramp.** Not applicable in Wave 4: no destructive route moves. L2/L6, if ported, go through the standard `apid` route ramp with the
parity cases above, behind the G1 decision.

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [`requests/cutover-fence-evidence.md`](requests/cutover-fence-evidence.md) | `gp-00-captain` | every route whose auth class carries a tenant principal (G1) |
| [`requests/wipe-covers-go-intents.md`](requests/wipe-covers-go-intents.md) | coordinating thread (Python wipe and erasure-runner owner) and the search-index consumer owner | `gp-22` slice 1 routes that write search intents; slice 3 (R12 mount) |
