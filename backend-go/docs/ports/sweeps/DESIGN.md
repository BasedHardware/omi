DESIGN: of the seven Scheduler-driven sweep routes, port two to `maintd` subcommands and one HTTP receipt to `apid` in Wave 4. The candidate-integration sweep becomes a per-row queue kind once the action-items provider port exists. Dream (sweep and canary) and summary auto-retry stay Python: paid LLM calls and owner-data writes.

# sweeps: Scheduler sweep routes in `backend-sync`

Lane `gp-46-sweeps`, Wave 4, **design only**. This document contains no Go code and no Python change.

- Python read at `origin/main` `eac3c43b5b1de4b8f2b3f047804f960d047016b7`. Every `path:line` below is at that commit,
  relative to `backend/` unless prefixed `backend-go/`.
- Branch base: `origin/go-port/integration` `86d97bfbbd99c5d43514f67e66ce273cb5971fe8` (Round 10).
- Production was not read: no Firestore, no logs, no Cloud Run or Scheduler state. Every schedule, deadline and lever below
  is the declared value in source (`deploy/scheduler/jobs.yaml`, env defaults). Cost figures are formulas, not measurements.
- The Go side builds on `scheduled-jobs` (`gp-18`): `backend-go/cmd/maintd` and `backend-go/internal/messagingmaint` are the
  precedent ([scheduled-jobs/DESIGN.md](../scheduled-jobs/DESIGN.md), Shape A). No `internal/maint` package exists; this
  design adds a family per job next to `messagingmaint`, as that design intends ("a later job adds one file").
- `SECURITY-FINDING: count=5 (redacted — see private tracker SCA-8351)`.

## 1. Inventory

### 1.1 Routes (7)

All seven are `include_in_schema=False` and mounted for roles `API_WORKERS` (`app_roles.py:193-197`): the public API
service and `backend-sync`/`backend-sync-backfill` share the routers. Scheduler targets only the worker services (`jobs.yaml`).

| # | Method and path | Python | Auth class | Trigger (prod, `jobs.yaml`) | What it does |
| --- | --- | --- | --- | --- | --- |
| S1 | `POST /v2/app-review-config/sweep` | `routers/app_review_config_sweep.py:97-100` → `services/app_review_config_lifecycle.py:596-688` | A1 Scheduler OIDC | `app-review-config-sweep-hourly` `17 * * * *`, deadline 300 s, `max_retry` 0 (`:477-496`) | expires review-hide leases older than their TTL, then reconciles each platform against the store's release state |
| S2 | `POST /v2/internal/app-review-config/submissions` body `{platform, version, version_code?, submitted_at}` | `routers/app_review_config_sweep.py:53-94` → `app_review_config_lifecycle.py:570-593` | A2 shared-secret header | the release pipeline (Codemagic) after a store submission | records a review-hide lease for one version (`DEFAULT_TTL` 14 days, `:55`) |
| S3 | `POST /v2/candidate-integrations/sweep` | `routers/candidate_integration_sweep.py:17-26` → `utils/task_intelligence/candidate_integration_sweeper.py:346-414` (`sweep_candidate_integrations`) | A1 | `candidate-integration-sweep` `*/15 * * * *`, deadline 120 s, prod only (`:231-251`) | bounded retry and dead-letter pass over the task-export outbox |
| S4 | `POST /v2/dream-agent/canary` | `routers/dream_sweep.py:25-28` → `utils/dream_canary.py:212-255` | A1 | `dream-agent-canary-half-hourly` `*/30 * * * *`, deadline 1740 s (`:252-270`) | one synthetic owner's Dream pass through the real lanes, then checks the encrypted report and Undo |
| S5 | `POST /v2/dream-agent/sweep` | `routers/dream_sweep.py:31-67` → `utils/dream_agent.py:1141-1231` | A1 | `dream-agent-sweep-hourly` `0,30 * * * *` on `backend-sync-backfill`, deadline 1740 s (`:209-230`) | drains due Dream owners for up to 1680 s (`config/dream_agent.py:21`) |
| S6 | `POST /v2/error-class-alerts/sweep` | `routers/error_class_sweep.py:15-20` → `services/error_class_sentinel.py:295-332` | A1 | `error-class-alerts-sweep` `*/15 * * * *`, deadline 600 s (`:435-455`) | fingerprints the trailing hour of ERROR+ log entries, compares them against a 7-day baseline, and raises firing metrics |
| S7 | `POST /v2/summary-auto-retry/sweep` | `routers/summary_auto_retry.py:13-16` → `utils/conversations/summary_auto_retry.py:139-182` | A1 | `summary-auto-retry-sweep` `*/15 * * * *`, deadline 600 s (`:456-476`) | claims up to 6 due failed summaries and re-runs the paid reprocess on them |

Every Scheduler entry has `max_retry: 0s` (Scheduler never retries). A failed tick waits for the next one.

### 1.2 Auth classes

| Class | Python | Rule | Go home |
| --- | --- | --- | --- |
| A1 Scheduler OIDC | `verify_cloud_tasks_oidc` (`utils/cloud_tasks.py:779-781` → `:745-776`) | Bearer ID token verified for audience `SYNC_TASKS_OIDC_AUDIENCE` (else `SYNC_TASKS_HANDLER_URL`, `:123-128`). The claims must have `email == SYNC_TASKS_INVOKER_SA` (`:154-155`) and `email_verified`. If either env value is unset the route returns `403` (`:753-756`), and that is the only thing that turns these routes off on a service. Returns `X-CloudTasks-TaskRetryCount` (`:773-776`). The prod audience is the sync-jobs handler URL `.../v2/sync-jobs/run` for all six Scheduler routes (`jobs.yaml`), so one identity and one audience authorize every route in the class. | `maintd` subcommands do not take HTTP. Cloud Scheduler starts the Cloud Run job directly (the `messaging-maintenance-hourly` shape, `jobs.yaml:127-145`), and the Cloud Run job's invoker IAM is the auth. If a route has to stay HTTP, `apid` uses the existing task-OIDC auth class with a **per-route audience**. |
| A2 shared-secret header | `record_review_submission` (`routers/app_review_config_sweep.py:66-94`) | `X-Review-Config-Token` compared with `hmac.compare_digest` against Secret Manager `APP_REVIEW_CONFIG_SUBMISSION_TOKEN` (`app_review_config_lifecycle.py:56-60,406-449`, value cached 60 s, `:67`). A missing secret and a bad token both answer the same `401` (`:78-88`). A stale `submitted_at` (outside −5 min…+15 min, `:98-102`) answers `409`, and a lease conflict answers `409` (`:93-94`). The body is validated first (`extra='forbid'`, X.Y.Z, Android requires `version_code`, `:31-50`): a bad body answers `422`. Per-IP rate limit of 10 per 60 s, fail-open (`route_policy_manifest.yaml:173`). | `apid`, behind a new auth class `secret-header` ([request](requests/apix-secret-header-auth-class.md)) |

### 1.3 Scope and side effects

"Tenant" means data under one account. "Global" means a document that belongs to no account.

| # | Firestore reads | Firestore writes / deletes | Other stores | LLM / external | Tenant data? |
| --- | --- | --- | --- | --- | --- |
| S1 | `app_review_config/{ios,android}`: one plain read before and one transactional read inside each update (`:379-403`) | `app_review_config/{platform}`: `set(merge=True)` in a transaction, only when changed (`:387-403`). No deletes. | process memory cache key `app_review_config:{platform}` deleted after each update (`:403`) | Secret Manager (ASC key, Play service account, `:406-430`). App Store Connect `GET appStoreVersions` paged (`:451-496`). Google Play creates an uncommitted **edit**, reads the production track, then deletes the edit (`:505-568`). A `409` on create is retried 5 times with 1–16 s backoff (`:516-523`). | no (global) |
| S2 | `app_review_config/{platform}` (transaction) | same document, one transactional `set` | Secret Manager (cached 60 s); rate-limit counter | none | no (global) |
| S3 | `candidate_integration_sweep_state/cursor`; collection group `candidate_integration_outbox` where `status ==` each of `failed, processing, pending`, ordered `__name__`, `select` metadata fields, at most 200 rows per invocation in total (`database/candidate_integration_outbox.py:668-711`, `sweeper:38-46`); per uid the task account generation; per row the outbox and control documents in transactions; the deletion marker per row | per row: outbox status transitions (`dead_letter`, `completed`, a claim), `users/{uid}/action_items/{task_id}` export fields on recovery (`sweeper:131-180`); the cursor document | none | **external write**: the user's task provider (create task) through `candidate_service.dispatch_task_integration_blocking` (`sweeper:313-321`), only for rows whose recorded outcome is pre-accept (`:90-96`) | **yes** |
| S4 | the synthetic owner's review, transcript-correction and Dream state | the synthetic owner's `review_changes`, `review_do_not_redo`, `transcript_corrections` (seeded and cleaned, `dream_canary.py:42-60,195-210`), Dream lease and spend | Dream capacity slots | **paid LLM** (a real Dream pass on the synthetic owner) | synthetic owner only (`config/dream_agent.py:162-169`: uid prefix `dream-canary-` plus a user-document marker) |
| S5 | `dream_due` due query (≤ 5000, `database/dream_scheduler.py:258-290`); discovery pages over `users` (≤ 20 × 499 rows, 120 s budget, `:80-175`); the required-intake rotation (`utils/memory/required_intake.py:412-424`); per owner, Dream state, seeds and the owner's memories, conversations and reviews | per owner: `dream_users/{uid}` lease, spend, dirty marks; `dream_due/{uid}`; `dream_spend`, `dream_global_spend`; **reversible edits to the owner's memories and conversations** through the review store, behind the Dream effect fence (`database/dream_effect_fence.py`) and the legal-hold destructive gate | Dream capacity slots; vector rebuilds on Apply | **paid LLM** (owner sessions, verifiers, judge); Vertex reserved-capacity probe | **yes** |
| S6 | none | none | Redis `errclass:baseline` hash (9-day TTL) and `errclass:alerted:<fp>` keys (6 h TTL) (`database/error_class_baseline.py:18-109`) | Cloud Logging `entries:list`, two passes of at most 60,000 entries each, 1000 per page, impersonating a logging-viewer service account (`error_class_sentinel.py:62-175`) | no (fingerprints and counts only) |
| S7 | collection group `summary_auto_retry` where `due_at <= now`, ordered `due_at`, 25 rows (`database/summary_auto_retry.py:63-67`); per row the deletion marker, the decrypted conversation, and the claim transaction (conversation, queue row, owner budget `_budget`, global budget `summary_auto_retry_budget/{day}`, attention item) | the claim transaction's writes; `forget` deletes the queue row on success or on a terminal skip (`:189-203`); everything the reprocess writes | none | **paid LLM** reprocess (`routers/pending_work.py:68-116` → `routers/conversations.py:1296`), at most 6 per pass, 3 at a time, 10 per owner per day and 500 per day globally (`summary_auto_retry.py:40-42`, `database/summary_auto_retry.py:32-33`) | **yes** |

Every route's work runs under `read_origin('job:<name>')` (`database/firestore_read_origin.py`), so Firestore reads are
attributed by job in `omi_firestore_*` metrics. The names are `job:app_review_config_sweep`,
`job:candidate_integration_sweep`, `job:dream_agent_canary`, `job:dream_agent_sweep`, `job:error_class_sweep` and
`job:summary_auto_retry_sweep`. S2 has no origin label.

## 2. Slice split

| Slice | Routes | Go shape | Why it maps cleanly, or why it stays | Gate before code |
| --- | --- | --- | --- | --- |
| **1** | S6 | family `internal/errclassmaint`, kind `error_class_sweep`, subcommand `maintd error-class-sweep`, adapters for Cloud Logging (read) and Redis (baseline) | No tenant data, no Firestore, no LLM. The core is a pure function from (entries, baseline, now) to (baseline′, fired), which can be vector-tested against Python's `evaluate_window` | one access change: the `maintd` job's runtime identity gets token-creator on the logging-viewer SA, accessor on the existing Redis password secret, and egress to the existing Redis ([request](requests/access-maintd-identities.md) item 1) |
| **2** | S1, S2 | family `internal/appreviewmaint`: kind `app_review_config_sweep` and subcommand `maintd app-review-config-sweep` for S1; an `apid` route on auth class `secret-header` for S2. Both use the same `rules` transforms | One global document per platform, written in a transaction. The transforms (`expire_config_entries`, `reconcile_ios_config`, `reconcile_android_config`, `record_submission_config`, `:144-365`) are pure and can be vector-tested. **The written field `hidden_versions` decides what reviewers and users see**, so this slice is user-visible: shadow first, then cut over | Secret Manager accessor for two store credentials and the submission token, plus a project-wide Firestore write grant, since Firestore IAM cannot be scoped to one collection ([request](requests/access-maintd-identities.md) item 2); `secret-header` auth class ([request](requests/apix-secret-header-auth-class.md)) |
| **3** | S3 | **no sweep**. Each outbox row becomes a queue job, kind `candidate_integration_dispatch`, tenant = uid, key = `candidate_id`, `RunAt` = `available_at`. The provider call runs under `Run.Guard` with a stable `Guarded.Operation`. The scheduled sweep is deleted, as `INVENTORY.md` #4 already concluded | The outbox is already per-row, generation-fenced and claim-leased. A queue gives it a worker, so nothing needs a sweep | the action-items provider dispatch port ([request](requests/candidate-integration-provider-port.md)). Design only in Wave 4 |
| stays Python | S4, S5 | none in Wave 4 | Paid LLM sessions. Reversible edits to owner data behind the legal-hold destructive gate. Per-owner state in top-level stores whose erasure the Python wipe owns (`account-lifecycle/DESIGN.md` G2.2, G3.1). S5 also hosts a second job, the required-intake retry rotation (`dream_agent.py:1161`), which has to be split out before S5 can move | revisit only with the Dream program. Any Go Dream `Stage` writer stays bound by `gp-28` G2.2 |
| stays Python | S7 | none in Wave 4 | Paid LLM reprocess through Python's `execute_reprocess`. Its effects (speaker learning, vectors, notifications) are not ported. It belongs to the finalization program (`internal/finalization`) as a kind per conversation with `RunAt` = due clock (`INVENTORY.md` #5), not to a sweep family | the finalization program's reprocess port |

Order: Slice 1 first. It proves a `maintd` job that calls an external service and writes a non-Firestore store, and it carries
the least risk. Slice 2 follows once its secrets are granted. Slice 3 waits on its port.

## 3. Custody and deletion invariants

These hold for every Go slice in this unit. Each one names its test.

| Id | Invariant | How Go holds it | Test |
| --- | --- | --- | --- |
| SW-C1 one run per tick | A duplicated Scheduler trigger, a Cloud Run retry or a manual execution never runs the same tick twice | Job key `<kind>:<tick>`, where the tick is the scheduled time floored to the job's cron period (`messagingmaint`'s tick key, shared as asked in [request](requests/maintd-tick-key.md)). Enqueue is idempotent on the key (`queue` `TestEnqueueIdempotencyProperty`), and each kind has its own ordered lane | `TestTwoRunnersOneTickSweepOnce` per family |
| SW-C2 bounded scan | No pass reads unboundedly | Typed `Config{Limit, Examine, Deadline}` per pass, validated at start-up. A pass stops at whichever bound it reaches first. The receipt records `examined`, `exhausted` and the stop reason | `rules.TestBudget` per family |
| SW-C3 read budget is printed | Every run states what it read (workspace rule for production Firestore readers) | The receipt carries `firestore_reads` (and `log_entries` / `redis_ops` for S6). `maintd` logs one line per run: `<kind> tick=<t> reads=<n> examined=<n> outcome=<o>`. Go read attribution reuses Python's `read_origin` names (§1.3) so one dashboard compares both runtimes | receipt golden test |
| SW-C4 no tenant write without the fence | Slices 1 and 2 write no tenant data, which archcheck enforces, not IAM: Firestore IAM cannot be scoped to one collection (their families import no `docstore.Fenced` tenant port, and their tenant is `system:<kind>`). Slice 3 writes outbox status and export fields only inside `docstore.Fenced(uid)` | The adapter has no unfenced tenant write method | `TestDeletingOwnerRowIsKeptAndCounted` (Slice 3) |
| SW-C5 external call only after a fresh fence | Slice 3 sends a provider call only from inside `Run.Guard`, after a deletion-marker read made **in that guard**, and checks the account generation in the same claim transaction (as `claim_candidate_integration_dispatch`, `database/candidate_integration_outbox.py:189-250`) | `Run.Guard` refuses after `Store.Erase` (`TestGuardReadsLeaseAfterWaitingForErase`) | `TestProviderCallNeverStartsForAnErasedTenant` |
| SW-C6 queue rows are erasable | Slice 3's queue jobs are a Go-written per-tenant store | `Store.Erase(uid)` removes them. The account wipe already calls Go's queue erase (`account-lifecycle/DESIGN.md` §6), and this unit is the one that has to name the store, per `account-lifecycle/requests/wipe-covers-go-intents.md` item 4 | `al-wipe-crash-at-<step>` gains the kind |
| SW-C7 no deletion of tenant data | Nothing in this unit hard-deletes tenant content. Slice 3's dead-letter is a status write | No delete method on any tenant port in these families | archcheck |
| SW-C8 legal hold | No Go slice performs a destructive operation, so none takes the `legal_hold_deletion_gates/{uid}` gate. Dream effects, which do, stay Python with their gate | stated in each family README | — |
| SW-C9 synthetic owner only (S4, if ever ported) | The canary acts only on a uid in the `dream-canary-` namespace that also carries the user-document marker | `rules.CanaryOwner(uid, userDoc)` is the only constructor of the owner a canary may touch | not in Wave 4 |

**Interaction with `gp-28` (account lifecycle).** Go adds one per-tenant store (Slice 3 queue jobs, SW-C6) and no
top-level Firestore store. Dream stays Python, so the Dream-store wipe coverage stays with `gp-28`
(`account-lifecycle/DESIGN.md` G2.2, G3.1) and is not reopened here. Slice 3 must not take traffic until `gp-28`'s G1–G3 contracts hold for the
`candidate_integration_dispatch` kind.

**Interaction with `gp-18` (`maintd`).** One binary with one file per subcommand (`cmd/maintd/main.go` registry). Each
job gets its own Cloud Run job, its own kind and its own lane, so a parked `app_review_config_sweep` blocks neither
`messaging_cleanup` nor `error_class_sweep`. `config.go` gains each job's keys, and an invalid value exits before
admission (D10), as in `messaging_cleanup`.

## 4. Cost per run

One unit is one tick. Python and Go do the same external work. Go adds one Postgres job row per tick, a checkpoint save
per step and lease heartbeats.

| # | Firestore reads | Firestore writes | External / paid | Runs per day |
| --- | --- | --- | --- | --- |
| S1 | 8: per platform, one plain read and one transactional read for TTL, then the same again for reconcile (`:600-627`) | ≤ 4, only when a document changed | 2 Secret Manager reads; ASC: `ceil(versions/200)` GETs; Play: 1 edit insert (+ ≤ 4 retries), 1 track GET, 1 edit delete | 24 |
| S2 | 1 transactional read | ≤ 1 | 1 Secret Manager read per 60 s per instance | per store submission |
| S3 | 1 cursor + ≤ 3 cursor-anchor reads + ≤ 200 projected rows + ≤ 1 generation read per distinct uid + 1–3 transactional reads per disposed row + 1 marker read per row that reaches dispatch | ≤ 1 per row + 1 cursor | ≤ 1 provider create per retried row, inside a 50 s budget (`sweeper:39`) | 96 |
| S4 | the synthetic owner's seed and state | seed, cleanup, lease, spend | one Dream pass (paid) | 48 |
| S5 | discovery ≤ 9,980 `users` rows (projected) + `get_all` chunks; ≤ 5000 `dream_due` rows; 1 deletion-marker read per due owner; per owner pass, Dream seed reads | per owner: lease, spend, dirty settle, effects | Dream sessions until 1680 s, concurrency `ceil(tpm/expected×2)` (`config/dream_agent.py:221-224`) | 48 |
| S6 | 0 | 0 | ≤ 120 `entries:list` calls (2 passes × 60 pages); a few Redis operations per class (HGET, HSET, EXPIRE, EXISTS; SET when firing) | 96 |
| S7 | 25 projected rows; per candidate: 1 deletion marker, 1 conversation, ~5 transactional reads | ~4 per claim, the reprocess's own writes, `forget` | ≤ 6 paid reprocesses per pass; ≤ 500 per day globally | 96 |

What the Go slices add: Slice 1 has no Firestore delta. Slice 2 has none either, since it uses the same reads (the Go
transform reads inside the transaction and skips the plain pre-read, so it reads 4 instead of 8). Slice 3 replaces a
15-minute scan of ≤ 200 rows (≤ 19,200 projected reads a day whether or not any work is due) with one queue claim per
row that actually changes. Slice 3 is the only slice with a read saving.

**The production number that would prove each slice.** Slice 1: Go's `fired` set equals Python's
`error_class_alert` log lines for the same windows, in shadow, for 7 days, and the dead-man metric stays silent. Slice 2:
the shadow `rules` output equals the document Python wrote, field for field, on every tick for 14 days (one TTL period).
Slice 3: `retried + recovered + dead_letter_*` per day equals Python's `candidate integration sweep` totals before the
sweep is removed, and no provider task is created twice (`external_task_id` uniqueness).

## 5. Implicit state

| Route | Implicit in Python | Explicit in Go |
| --- | --- | --- |
| all A1 | **Exclusion between ticks rests on deadlines alone**. The Scheduler deadline is shorter than the period (S1 300 s/1 h, S3 120 s/15 min, S6 600 s/15 min, S7 600 s/15 min), and S5's drain bound of 1680 s fits inside its 30-minute period (`jobs.yaml:211-229`). A slow instance can still be running when Scheduler gives up, and Scheduler does not cancel the server | SW-C1: one job row per tick in an ordered lane. A tick that is still running holds the lane |
| all A1 | The route is off on a service only because the OIDC env is unset there (`cloud_tasks.py:753-756`). The routers are mounted on the public API role too | `maintd` has no HTTP surface. An `apid` route that must stay HTTP is registered only in a worker build, which archcheck checks |
| all A1 | `retry_count` from the task header is passed to every handler and used only by S5 (telemetry) | Not ported. The queue's attempt counter is authoritative |
| S1 | **Two process-local caches**: the serving reader's memory cache is invalidated only on the instance that wrote (`:403`), so other instances serve the old `hidden_versions` until their cache TTL lapses. The submission secret is also cached 60 s per process (`:67`) | The Go reader's cache TTL is stated in config and in the receipt. Cutover keeps the same reader, so the staleness window does not change. Go adds no cache of its own |
| S1 | **The pre-read and the transactional update are separate reads.** Counts come from the pre-read and the write from the transaction (`:600-627`), so a submission that lands between them can make the reported count differ from what was written | The transform runs once, inside the transaction, and returns both the document and the counts |
| S1 | **One open Play edit per app** is the store's own lock. A collision with the release train shows up as a `409`, retried with backoff | Same retry policy, typed `Config`. A collision that persists is cause `app_review_store_busy` (retryable), and the TTL half of the pass still commits |
| S1 | `now` is the server clock, used for both TTL and staleness | `clock.Clock` read once per attempt |
| S2 | The staleness window −5 min…+15 min is relative to the receiver's clock (`:98-102`) | Same window in `rules`, pinned by vectors at both boundaries |
| S3 | **The scan position persists between invocations** in a cursor document (`database/candidate_integration_outbox.py:622-652`). A failed cursor write is logged and ignored (`sweeper:405-413`), so the next pass rereads the prefix | Gone with the sweep: each row is its own job |
| S3 | A per-invocation cache of uid → generation (`sweeper:108`, `_generation`) | The generation is read in the claim transaction, never cached |
| S3 | **Two lease clocks**: the claim's 300 s lease and the sweep's 1 h reclaim (`sweeper:40-46`). The difference keeps a queued inline job from losing its row | One lease (`queue`), with heartbeats while the provider call runs |
| S5 | **A second job inside the first**: required-intake retry runs before any Dream work, within the same 1680 s timeout (`dream_agent.py:1161`) | If ported, a separate kind |
| S5 | The half-hour kill switch is decided by request headers: the Scheduler job name and the `:30` minute of the schedule time (`dream_sweep.py:20-45`) | Not ported in Wave 4 |
| S6 | The firing-gauge set `_firing_labels` is process-global (`error_class_sentinel.py:89`), so gauges reset when an instance restarts | The receipt carries the fired set. Gauges are derived from the last receipt, not from process memory |
| S6 | The Cloud Logging view lags by about 20 minutes. The measured hour ends 20 minutes ago (`:67-70`), and overlapping windows are merged with `max`, not summed (`database/error_class_baseline.py:29-58`) | Same constants in `rules`, vector-tested. The `max` merge makes a re-run of the same tick idempotent |
| S7 | The kill switch is read once per pass (`summary_auto_retry.py:89-91`). Caps come from env on every claim | Not ported in Wave 4 |

## 6. Crash and race table

"Durable" means what is on disk when the step is interrupted. Python behaviour is stated where the Go slice differs.

| Event | Route | Durable at that point | Who finishes | What a retry or the next tick sees | Concurrent account deletion |
| --- | --- | --- | --- | --- | --- |
| **Duplicate Scheduler trigger** (manual run, overlapping tick) | S1 | Python: both runs transact on the same document, and each transform is idempotent on its input. Go: one row per tick (SW-C1) | the first run | the second finds the row leased or done | n/a (global) |
| | S3 | Python: rows are claimed per row, a live claim is skipped (`skipped_live_lease`), and the cursor write is last-writer-wins. Go: no sweep exists | the row's own job | n/a | each job checks the fence in its own guard (SW-C5) |
| | S6 | Python: baseline buckets merge with `max`, and alert dedupe is a 6 h key, so a duplicate neither double-counts nor re-fires. Go: one row per tick | the first run | the same fired set | n/a |
| **Mid-sweep crash** | S1 | Each platform's update is its own transaction. Either TTL has committed for a platform or it has not | the next tick (Python), or the lease takeover (Go) that resumes at the saved step `ttl` → `ios` → `android` | the same transforms over what remains. A Play edit left open by a dead process expires on the store side, and the next insert may meet `409` and back off | n/a |
| | S3 (Go) | per-row job state | the lease takeover | a provider call that was in flight when the process died is in doubt. The row's recorded outcome decides: pre-accept → retry; ambiguous → dead-letter `in_doubt`, never posted twice (`sweeper:90-96`) | Guard refuses after erase |
| | S6 | nothing in Firestore. Redis partially updated per class | the next tick | the `max` merge makes the partial update converge | n/a |
| **Concurrent user deletion** | S3 | the deletion marker | the wipe | Go: the fenced write returns `ErrOwnerDeleting`, and the row is kept and counted `kept_owner_deleting`. `Store.Erase` then removes the job | the wipe's own deletes run without interference |
| | S1, S2, S6 | n/a | n/a | n/a | not affected: no tenant data |
| | S5, S7 (Python) | each one's own fences | Python | unchanged by this unit | governed by `gp-28` |
| **Runaway Firestore scan** | S3 | Python bounds: 200 rows, 50 s, one read of each status per invocation (`sweeper:38-39`, `:363-404`). A large dead-letter backlog never enters the scan (`dead_letter` is not in `SCAN_STATUSES`) | — | — | — |
| | S5 | Python bounds: discovery ≤ 20 pages and 120 s; the due query ≤ 5000; the drain 1680 s | — | — | — |
| | Go slices | `Config.Examine` and `Deadline` per pass (SW-C2). A pass that hits a bound records `exhausted=false` and the stop reason | the next tick continues from the receipt's cursor | the backlog is visible as `oldest_kept` age | — |
| **Store API outage or credentials missing** | S1 | TTL has committed (it runs first for both platforms, `:600-604`) | the next tick | Python fails open to TTL-only for the failed platform, counting `store_errors`. Go matches it: outcome `DoneWith` and cause `app_review_store_unavailable` in the receipt; the job does not fail | n/a |
| **Log read truncated or denied** | S6 | nothing written | the next tick | Python fails closed and fires no alert on that tick (`:316-322`). Go keeps that rule: `rules.Evaluate` is not called when either pass is truncated or failed | n/a |
| **Redis unavailable** | S6 | nothing | the next tick | the job ends `Retry` with cause `error_class_baseline_unavailable`. Missing baselines read as absent and could produce spurious "new" firings, so a run with no Redis fires nothing | n/a |
| **Secret rotated mid-flight** | S2 | the old value is cached ≤ 60 s per process | — | a receipt signed with the new secret can get `401` for up to 60 s. Go keeps the window and states it, and the pipeline retries | n/a |
| **Queue database unreachable** | Go slices | nothing new | Cloud Run retry, then the next tick | `maintd` exits non-zero and no row is created, so the missing tick is visible | n/a |

## 7. Departures from Python (proposed)

| Id | Python | Go | Why | Asserted by |
| --- | --- | --- | --- | --- |
| SW-D1 one-run-per-tick | Overlap is bounded by deadlines | queue key per tick, ordered lane | structural | `TestTwoRunnersOneTickSweepOnce` |
| SW-D2 receipt | counts go to log lines and metrics only | the job row's checkpoint is the receipt (counts, reads, bounds, stop reason) | evidence that can be queried, and "did not run" can be told apart from "ran, did nothing" | golden receipts |
| SW-D3 transform-in-transaction (S1) | counts from the pre-read, the write from the transaction | one transform inside the transaction returns both | counts equal writes | vector `ar-count-equals-write` |
| SW-D4 sweep-becomes-jobs (S3) | a 15-minute scan with a cursor | one job per outbox row | removes the scan and the second lease clock | `INVENTORY.md` #4; Slice 3 ORACLE |
| SW-D5 no-HTTP for Scheduler jobs | an HTTP route behind one shared OIDC identity | a Cloud Run job started by Scheduler, with per-job invoker IAM | the identity that may start each job is scoped to that job | WIRING (Slice 1) |
| SW-D6 closed causes | free-form exception types in logs | declared causes per kind (`*_store_unavailable`, `*_baseline_unavailable`, `*_rejected`, `*_step_failed`) | contract D3 | `TestStoreFailuresMapToDeclaredCauses` per family |

## 8. Oracle (per slice, details at slice time)

- **Slice 1:** table tests for `rules` (thresholds 20/50/×5, WARNING doubling, INFO never fires, the `max` merge, 7-day
  bucket expiry, 6 h dedupe). Vectors are recorded by running Python's `evaluate_window` against a fake Redis on fixed
  entry fixtures (synthetic log text only), and the fingerprint function is ported with Python's
  `utils/error_class_fingerprint.py` fixtures as its vectors.
- **Slice 2:** vectors for each pure transform, recorded from Python on fixed documents and clocks: TTL boundary, tombstone
  kept, iOS terminal states, Android completed versus pending codes, replayed receipt does not extend, adoption of a
  legacy hide. Parity cases for S2: `401` (no header, wrong token, secret unavailable, same body), `409` stale at both
  boundaries, `422` bodies.
- **Slice 3:** Firestore-emulator vectors for each disposition in `CANDIDATE_INTEGRATION_SWEEP_DISPOSITIONS`, a
  two-runner test, and an erase-while-leased test.

## 9. Requests

| File | To | Blocks |
| --- | --- | --- |
| [requests/maintd-tick-key.md](requests/maintd-tick-key.md) | `gp-18-scheduledjobs` / captain | Slices 1–2 |
| [requests/access-maintd-identities.md](requests/access-maintd-identities.md) | captain, then David (access change, ruling R-20261022-01) | Slices 1–2 |
| [requests/apix-secret-header-auth-class.md](requests/apix-secret-header-auth-class.md) | `gp-01-apix` | Slice 2 (S2) |
| [requests/candidate-integration-provider-port.md](requests/candidate-integration-provider-port.md) | action-items unit | Slice 3 |

## 10. Decision and ETA

Two shapes were considered.

**Shape A (chosen): reuse the `gp-18` pattern.** Each Slice 1–2 job is a family with `unit.go`, `ports.go`, `service.go`
and `rules/`, hosted by a `maintd` subcommand. Slice 3 is an ordinary queue kind with no sweep.

**Shape B (rejected): one `apid` "sweeps" handler set** that keeps the HTTP routes and the shared OIDC identity. It
preserves Python's exclusion-by-deadline, needs a per-route audience change on Scheduler anyway, and would put
long-running work inside request deadlines. That is the property that makes S5 a 28-minute HTTP request today.

ETA (hours): Slice 1 is 7 (rules 1.5, Logging and Redis adapters 2, family and queue tests 1.5,
vectors 1, documents 1). Slice 2 is 9 (rules and vectors 3, store adapters 2.5, `apid` route 1.5, shadow wiring 1,
documents 1). Slice 3 is design only in Wave 4 (2 to write its ORACLE once the port lands). This dossier took 3.
