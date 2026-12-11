DESIGN: `cmd/gatewayd` is a Go replacement for the `llm-gateway` deployable in which every paid provider call is claimed before dispatch on the keyed routes, recorded in the ledger inside the request that made it, and refused by the store itself for an account being deleted.

Lane `gp-11-gateway-http`, unit `gateway`. Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (2026-12-10). All `path:line` citations are at that commit and relative to `backend/`.

Status: draft, staged. Nothing here serves. Slices 1 and 2 of the plan at the end are the ones this lane codes; the rest of the service is designed here and listed as not done.

## Python behaviour being replaced

One FastAPI app, `llm_gateway.main:app` (`llm_gateway/main.py:52`), on GKE (`charts/llm-gateway/prod_omi_llm_gateway_values.yaml`: 2 to 20 replicas). Six routers (`main.py:90-95`).

### Routes

| Method and path | Python | Auth | Streams | Keyed | Slice |
| --- | --- | --- | --- | --- | --- |
| `GET /health` | `routers/health.py:15` | none | no | no | 1 |
| `GET /ready` | `routers/health.py:20` | service token | no | no | 1 |
| `GET /metrics` | `routers/metrics.py:14` | `METRICS_SECRET` bearer | no | no | 1 |
| `POST /v1/embeddings` | `routers/embeddings.py:46` | service token | no | no | 1 |
| `POST /v1/chat/completions` | `routers/openai_compatible.py:102` | service token | when `stream` is true | refuses a key (`:109`) | 2, 3 |
| `POST /v1/chat/completions/operations` | `openai_compatible.py:115` | service token | no | required | 2 |
| `GET /v1/chat/completions/operations/{key}` | `openai_compatible.py:134` | service token | no | lookup | 2 |
| `POST /v1/chat/completions/operations-v2` | `openai_compatible.py:114` | service token, caller `backend`, managed credentials | no | required | later (notes v2) |
| `GET /v1/chat/completions/operations-v2/{key}` | `openai_compatible.py:139` | service token, caller `backend` | no | lookup | later |
| `POST /v1/images/generations` | `openai_compatible.py:438` | service token | no | no | later |
| `POST /v1/messages` | `routers/anthropic_messages.py:52` | service token | when `stream` is true | no | 4 |
| `POST /v1/systemone` | `routers/systemone.py:47` | service token | no | no | later |

No route has an entry in `route_policy_manifest.yaml` (that manifest covers `main:app`); every `Policy` in this unit is "policy first stated in Go".

### Authentication and identity

- Who may call: a request with `Authorization: Bearer <token>` equal (constant time) to `OMI_LLM_GATEWAY_SERVICE_TOKEN`, or the legacy `LLM_GATEWAY_SERVICE_TOKEN` when the first is unset or blank (`gateway/auth.py:155-166`), plus `X-Omi-Service-Caller` naming a caller in `LLM_GATEWAY_ALLOWED_CALLERS` (default `backend,pusher`, `auth.py:24,147`; prod sets `backend,omi-web,omi-admin-dashboard`).
- Rejections, in this order (`auth.py:90-131`): no token configured, `503 {"detail":"llm gateway service auth is not configured"}`; missing or wrong bearer, `401 {"detail":"invalid service authentication"}` with `WWW-Authenticate: Bearer`; no caller header, `403 missing service caller`; malformed caller or identity headers, `403 invalid service caller`; caller not allowed, `403 service caller is not allowed`.
- The end user is **asserted by the caller**, not authenticated by the gateway: `X-Omi-User-Uid` (1 to 256 chars after trim, optional), `X-Omi-Tenant-Id` (optional), `X-Omi-LLM-Feature` (`^[a-zA-Z0-9_.-]+$`, at most 128), `X-Omi-App-Platform` (closed set `desktop|mobile|web`, anything else becomes absent), `X-Omi-Lane` and `X-Omi-Client-Platform` (closed generated sets, anything else becomes `unknown`) (`auth.py:39-88`).
- Request id: `X-Omi-Request-Id` is accepted only as a canonical UUID, otherwise a fresh UUID4 is minted; it is echoed on every response (`gateway/request_context.py:18-29`, `main.py:71-87`).
- An unhandled exception is `500 {"detail":"internal server error"}` (`main.py:57-68`).

### Credentials: company-paid versus BYOK

- A request that carries any `X-Omi-Byok-<provider>-Key` header (provider `^[a-z][a-z0-9_-]*$`, value non-blank) is BYOK with source `service_forwarded_byok`; otherwise it is company-paid with source `omi_managed` (`idempotency_request.py:19-36`, `openai_compatible.py:363-367`).
- Company-paid keys come from the process environment per provider (`providers.py:1139-1153`); a missing key is `invalid_config`.
- A BYOK request never falls back to a company key: a route that allows it is refused as a config error (`executor.py:1269-1282`), a provider with no forwarded key is `missing_byok_key` (`executor.py:701-708`), and BYOK failure classes are never fallback-eligible (`credentials.py:128-138`).
- Payer in the ledger is `byok` or `omi`; a BYOK attempt is recorded with `cost_status=not_omi_cost` and zero cost (`accounting.py:914-915`).

### Chat completions (unkeyed)

`openai_compatible.py:144-340`: parse JSON object; resolve the lane (`model` must be an `omi:auto:` lane) and validate; build the accounting context; optional proactivity budget context; then either stream or execute. Errors are OpenAI-shaped: `{"error":{"message","type","param","code"[,"failure_class"][,"provider_rejection"]}}` with the status from `_status_code_for_error` (`:370-434`).

Execution (`executor.py:132-232`): pick the serving route (active, or last-known-good when the active route is shadow, disabled or outside its canary sample: `:419-438,471-500`); try the route's provider refs in order (`:676-778`); each ref is retried up to `route.retry.max_attempts` for the three retryable classes with jittered backoff on 429 (`:503-509,631-673,781-999`); on failure, if eligible, repeat on the last-known-good route (`:215-232`). Flex-first and background-Flex variants add one cheaper attempt before the standard one on named lanes (`:529-614`).

### Streaming

`openai_compatible.py:550-852`. The gateway opens the provider stream and waits for the **first non-empty chunk** before it commits to a response (`:627-632`): a failure before output can still move to the next provider ref (`:643-663`); after the first chunk it cannot. Bytes are passed through unchanged; a decoder (`gateway/sse.py:17-42`, frames up to 1 MiB) watches for usage, finish reason and `[DONE]`. OpenAI-compatible providers get `stream_options.include_usage=true` forced on (`:877-884`). Exactly one terminal observation is made per stream, in `finally` if nothing else fired (`:702-733,846-852`):

| How the stream ended | `outcome` / `error_class` | `usage_status` |
| --- | --- | --- |
| `[DONE]` seen | `success` / `none` | `confirmed` when a usage frame was seen, else `not_reported` |
| EOF without `[DONE]` | `error` / `eof_before_terminal_marker` | `indeterminate` |
| provider failure mid-stream | `error` / `<class>_midstream` | `indeterminate` |
| client went away | `cancelled` / `client_cancelled` or `consumer_abandoned_stream` | `indeterminate` |
| empty stream | `error` / `empty_stream_before_output` | `indeterminate` |

Mid-stream failure is surfaced to the client as a broken stream; there is no error frame and no fallback.

### Idempotency protocol (keyed routes)

`gateway/idempotency.py`, `gateway/idempotency_store.py`.

- Key: exactly one `Idempotency-Key` header holding a canonical lowercase UUID (`idempotency.py:59-67,140-143`).
- Scope: `sha256(json([environment, caller.name, owner_uid, tenant_id, key]))` hex; `environment` is `LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT` (`dev|prod|local`) (`idempotency_store.py:53-59`). The owner uid is required.
- Fingerprint: `HMAC-SHA256(HKDF(secret, salt=owner, info="llm-gateway-idempotency-v1/fingerprint"), canonical)` where `canonical` is `json.dumps([body, credential_source, forwarded_keys(, property_orders)], sort_keys=True, separators=(",",":"))` (`idempotency_request.py:87-92`, `idempotency_store.py:91-115`). The provider keys and the prompt are never stored; a keyed digest stops a reader of the claim from testing candidate prompts.
- Before the provider call, one transaction reads the deletion marker and the claim and, when the claim is absent, creates `users/{owner}/llm_gateway_idempotency_claims/{scope}` with `state=pending`, a random `claim_token`, `started_at`, `expires_at = now + 30 d` (`idempotency_store.py:137-158`).
- One provider attempt at most (`openai_compatible.py:220`), on a provider in `{openai, openrouter, anthropic}` (`idempotency.py:36`, `openai_compatible.py:194-198`).
- After the call, a second transaction (still holding the claim token) either creates `users/{owner}/llm_gateway_idempotency_results/{scope}` (`AES-256-GCM`, key from HKDF purpose `result`, AAD the scope, plaintext `status(2 bytes) || body`, TTL 24 h) and sets `state=committed`, or sets `state=indeterminate` when the response is a 5xx, missing, or larger than 256 KiB (`idempotency_store.py:199-229`, `idempotency.py:178-183`).

What a POST with the same key gets (`idempotency_store.py:160-182`):

| Stored state | Same body | Response |
| --- | --- | --- |
| no claim | any | claims, dispatches |
| any | different fingerprint | `409 idempotency_conflict` |
| `pending`, younger than 5 min | yes | `409 idempotency_pending`, `Retry-After: 2` |
| `pending`, older than 5 min (the first holder crashed or is still running) | yes | `409 idempotency_indeterminate` |
| `indeterminate` | yes | `409 idempotency_indeterminate` |
| `committed`, result live | yes | the stored status and body, `X-Omi-Idempotency-Key: <key>` |
| `committed`, result older than 24 h | yes | `410 idempotency_expired` |
| claim older than 30 d | yes | `410 idempotency_expired` |
| claim written under another environment | yes | `503 idempotency_store_unavailable` |
| owner's deletion marker blocks | any | `403 idempotency_owner_unavailable` |

A lookup (`GET .../operations/{key}`) runs the same read with no fingerprint and no create: a committed 200 is replayed, a committed non-200 is `404 idempotency_not_found` (`409 idempotency_no_completion` on v2), an absent claim is `404 idempotency_not_found`. Every protocol error is `{"error":{"code":C,"message":C}}` with `Cache-Control: no-store` (`idempotency.py:104-109`). Other protocol errors: `400 idempotency_invalid_key`, `400 idempotency_owner_required`, `400 idempotency_proactivity_unsupported`, `400 idempotency_invalid_body`, `400 idempotency_nonstreaming_object_required`, `400 idempotency_managed_notes_required`, `400 idempotency_operations_route_required` (a key on the unkeyed route), `413 idempotency_request_too_large` (body over 1 MiB), `503 idempotency_disabled`, `503 idempotency_environment_unavailable`, `503 idempotency_store_busy` (`Retry-After: 2`), `503 idempotency_store_unavailable`.

A successful first POST carries `X-Omi-Idempotency-Key`; a 5xx first POST is returned without it and counted `indeterminate` (`idempotency.py:204-214`).

Notes v2 (`gateway/notes_operation_store.py:47-189`) keeps the claim, the sealed result and the accounting attempt in **one** document, `llm_gateway_attempts/notes_v2_{scope}`, and settles result, attempt fields, the per-user-day rollup and (when asked) `users/{owner}/llm_usage/{date}` in one transaction.

### Accounting

- One `ProviderAttempt` is recorded per provider call, success or failure, in an in-memory `AttemptTrace` (`accounting.py:101-185`).
- After the response is produced, `schedule_attempt_trace` starts a background task per trace (`accounting_sink.py:23-41`); each attempt becomes an event (`accounting.py:672-766`) with `attempt_id = "<invocation uuid4>:<ordinal>"` and is written with a 1 s timeout (`accounting_sink.py:62-84`). At most 1,000 traces are pending per process; more are counted `dropped` (`:32-34`).
- The write (`database/llm_gateway_accounting.py:71-124`): with a uid, one transaction reads the deletion marker, creates `llm_gateway_attempts/{attempt_id}` and merges increments into `llm_gateway_user_days/{date}_{sha256(uid)[:16]}` (`:127-148`); a blocking marker writes nothing and is counted `account_deleted`. Without a uid the attempt is created unfenced and the rollup is skipped (`:122`, `:226-228`). `AlreadyExists` is `duplicate`.
- Before that write, outside the transaction, Python reads `users/{uid}` twice for `subscription` (`:151-175` and `database/llm_usage.py:48-78`) and computes a usage-units shadow annotation (`database/usage_units.py:187`).
- Prod: `LLM_GATEWAY_ACCOUNTING_ENABLED=true`, write timeout `1`, max pending `1000`.

### What I could not read

- Production values of secrets and of flags held in Firestore (`OMI_FLAGS_SOURCE`); the prod values file was read for env-declared flags only.
- `gateway/proactivity_budget.py`, `vertex_cache.py`, `vertex_embedding_cache.py`, `vertex_pt_policy.py`, `vertex_wire.py`, `vertex_schema.py`, `metrics.py` and `config_loader.py` were read at outline level (signatures, module state); their slices are not coded here.

## Imports from outside `llm_gateway` (48 lines) and whether Go needs them

| Import (first site) | Used for | Go |
| --- | --- | --- |
| `config.desktop_gemini_attribution_generated` (`auth.py:11`, `accounting.py:21`) | closed sets for `X-Omi-Lane`, `X-Omi-Client-Platform` | yes: two closed sets supplied as config to `rules` (gp-10 or generated JSON); until then tags normalise to `unknown` |
| `database.llm_gateway_accounting` (`accounting_sink.py:9`, `notes_operation_store.py:13`, `notes_result_sweep.py:10`) | ledger write, collection names, rollup update | yes: `adapters/gatewaystore` |
| `utils.executors` (`accounting_sink.py:12`, `idempotency.py:24`, `proactivity_budget.py:27`, `providers.py:58`) | thread pools for blocking Firestore and auth calls | no: goroutines; the bounded settlement pool becomes a bounded in-flight count in the handler |
| `utils.llm.prompt_cache` (`cache_policy.py:16`, `proactivity_budget.py:26`) | cache breakpoint constants | policy plane (gp-10) |
| `config.jev_decisions`, `utils.llm.vertex_pt_routing`, `utils.llm.model_constants`, `utils.llm.gateway_client.feature_auto_lane_id`, `utils.llm.model_config` (`config_loader.py:11-24`) | config generation | policy plane (gp-10) |
| `utils.llm.model_config.uses_explicit_cache_and_chat_sanitizer`, `utils.llm.model_constants.LUNA_MODEL` (`executor.py:65-66`) | provider-request shaping | policy plane: the plan hands this lane the finished provider request |
| `utils.log_sanitizer.sanitize` (`executor.py:67`, `providers.py:64`) | scrub provider error text when `LLM_GATEWAY_EXPOSE_PROVIDER_ERROR_DETAILS=true` | no: subtracted (see Subtract) |
| `utils.observability.reasons`, `utils.observability.fallback` (`executor.py:68`, `metrics.py:18`, `reserved_fallback.py:5`) | closed metric labels | yes, as this unit's own closed types |
| `config.refactor_modes.default_on` (`idempotency.py:18`) | `LLM_GATEWAY_IDEMPOTENCY_ENABLED` kill switch | yes: one typed config field read in `cmd/gatewayd` |
| `utils.llm.idempotency_request` (`idempotency.py:31`, `openai_compatible.py:14`) | v2 route and header names | yes: constants |
| `database._client`, `database.account_deletion_marker`, `database.account_deletion_policy` (`idempotency_store.py:18-20`) | pinned customer-project Firestore client, marker document, blocks-access rule | `platform/docstore` (`Fenced`, `Blocks`) |
| `utils.llm.margin_attribution` (`metrics.py:12`, `openai_compatible.py:16`) | margin header parse for named lanes | later slice |
| `utils.llm.background_flex` (`openai_compatible.py:16`) | Flex budget header names | later slice |
| `database.llm_usage`, `database.usage_units` (`notes_operation_store.py:14-15`) | plan id, daily usage update, usage-units shadow | plan id: yes (pure rule). Usage-units shadow: **not ported here** (request `usage-units-shadow.md`) |
| `config.proactivity_v2` (`proactivity_budget.py:16`) | proactivity envelope | later slice |
| `utils.llm.vertex_reservation_*`, `config.vertex_reservations`, `utils.llm.vertex_policy_metrics` (`providers.py:59-63`, `vertex_pt_policy.py:28-31`) | Vertex provisioned-throughput routing | Vertex slice |
| `config.llm_spend` (`vertex_embedding_cache.py:21`) | embedding dedupe switch | Vertex slice |
| `database.firestore_tier_context.FirestoreTierMiddleware` (`main.py:17`) | per-request Firestore tier tag | no: Go opens one client per database in `cmd/gatewayd` |
| `utils.metrics.metrics_response` (`routers/metrics.py:7`) | Prometheus exposition | the shell's `/metrics` |

## Reads

| What | When |
| --- | --- |
| `account_deletions/{uid}` (in transaction) | every keyed claim, lookup and settle; every attributed ledger write |
| `users/{uid}/llm_gateway_idempotency_claims/{scope}` | keyed claim, lookup, settle |
| `users/{uid}/llm_gateway_idempotency_results/{scope}` | keyed replay and lookup of a committed claim |
| `users/{uid}` field `subscription` | attributed ledger write (tier and plan id) |
| `llm_gateway_attempts/notes_v2_{scope}` | notes v2 lookup and replay (later slice) |
| Provider HTTPS: `api.openai.com/v1`, `openrouter.ai/api/v1`, `api.perplexity.ai`, `api.anthropic.com/v1`, Vertex AI | one per provider attempt |

No Redis key, no bucket, no queue is read by the slices coded here. Later slices (proactivity budget, Vertex reservation state) read state this note has not traced.

## Writes

| What | Shape |
| --- | --- |
| `users/{uid}/llm_gateway_idempotency_claims/{scope}` | create `{fingerprint, key_version, claim_token, state, environment, started_at, expires_at}`; update `state`, `result_expires_at` |
| `users/{uid}/llm_gateway_idempotency_results/{scope}` | create `{sealed, expires_at, environment}` |
| `llm_gateway_attempts/{invocation}:{ordinal}` | create, immutable; fields of `AccountingEvent.as_dict` (`accounting.py:385-439`) plus `subscription_tier`, `plan_id`, `plan_attribution_status`, `cost_attribution_status`, `cost_exclusion` |
| `llm_gateway_user_days/{date}_{uid_hash}` | merge: `attempts`, `cost_micro_usd_sum`, `cost_<provider>`, `fc_<feature class>`, `attempts_unpriced` increments; last-seen `app_platform`, `subscription_tier`, `plan_id` |
| Later slices: `llm_gateway_attempts/notes_v2_{scope}`, `users/{uid}/llm_usage/{date}` | notes v2 |

Stored field names and types are the Python documents' exactly; both runtimes must be able to serve the same key during a ramp. The fingerprint and the sealed result are byte-compatible (same HKDF, HMAC, AES-GCM layout and canonical JSON, proven by vectors recorded from Python).

## Cost per unit

Firestore operations per request, Python today against this design. "tx" means inside one transaction.

| Request | Python | Go |
| --- | --- | --- |
| Unkeyed chat or embeddings, with uid, one attempt | 2 reads of `users/{uid}` + tx(1 marker read, 1 create, 1 merge) | tx(1 marker read, 1 read of `users/{uid}`, 1 create, 1 merge): one read fewer |
| Same, no uid | 1 create | 1 create |
| Same, N attempts | N times the row above, concurrently | one transaction: 1 marker read, 1 user read, N creates, 1 merge |
| Keyed POST, first time | tx(marker, claim read, claim create) + provider + tx(marker, claim read, result create, claim update) + the unkeyed ledger write (2 reads + tx of 1 read, 2 writes) = 7 reads, 5 writes, 3 transactions | tx(marker, claim read, claim create) + provider + tx(marker, claim read, user read, result create, claim update, attempt create, rollup merge) = 5 reads, 5 writes, 2 transactions |
| Keyed POST, replay | tx(marker, claim, result) | the same 3 reads |
| Keyed GET | tx(marker, claim, result) | the same |

Paid calls per request are never more than Python's: the same attempt bounds, and on the keyed routes exactly one.

## The production number that would prove it

- `llm_gateway_keyed_provider_attempts_total` against `llm_gateway_idempotency_outcomes_total{method="post",outcome="committed"}` plus `{outcome="indeterminate"}`: provider dispatches on the keyed route must equal claims settled. Any excess is a second paid dispatch for one key.
- `llm_gateway_accounting_events_total{delivery}`: the share of `failed`, `dropped` and `account_deleted` against `written`. In Go `dropped` does not exist; `failed` on the keyed route is zero by construction (the result is not delivered when the ledger write does not commit).
- Reconciliation, offline: provider invoice line count per day against `llm_gateway_attempts` documents with `outcome=success` for that day.

## Implicit state

| Python state | Where | Go |
| --- | --- | --- |
| Gateway config cached for the life of the process | `routers/dependencies.py:14-16` (`lru_cache`) | one immutable snapshot loaded at start-up by the policy plane (gp-10); a request holds one snapshot from first use to last |
| Provider registry and its HTTP clients | `dependencies.py:19-36`, `openai_compatible.py:79`, `anthropic_messages.py:49` (module globals, lazily built) | built once in `cmd/gatewayd/main.go`, passed down, closed on shutdown |
| Environment read per call: service token, allowed callers, provider keys, idempotency environment and secrets, accounting switches, response size cap | `auth.py:147-166`, `providers.py:1150,1440`, `idempotency.py:137`, `idempotency_store.py:77-96`, `accounting_sink.py:105-126` | read once in `cmd/gatewayd/config.go` into a typed value; `gatewayd -print-env` lists every key. A rotated secret needs a restart, which is how the chart delivers one anyway |
| Background accounting tasks that outlive the request, bounded at 1,000, drained for one write timeout at shutdown | `accounting_sink.py:19,23-48` | none. The ledger write runs inside the request, after the body is flushed (`Reply.Settle`), so shutdown drain covers it and there is no overflow path |
| `_settlement_slots` semaphore and the settlement thread pool: a settle keeps running after the HTTP waiter is cancelled | `idempotency.py:48,184-203` | settle runs in the request with a context detached from client cancellation and bounded by its own deadline; in-flight keyed requests are bounded by a counted limiter held in the unit's service value |
| Claim ownership is a random `claim_token` held only in process memory | `idempotency_store.py:121,206` | the same, and that is deliberate: a process that dies loses the token, so nobody can settle the claim, and it reads as `indeterminate` after the pending window. Named in the crash table |
| The pending window (5 min) is a wall-clock guess that the first holder is still running | `idempotency_store.py:29,174` | kept as a named constant with its rule tested; the route timeout must stay below it (start-up check: every keyed lane's `request_ms` < 5 min, else refuse to start) |
| `datetime.now()` in claim, settle and event building | `idempotency_store.py:140,203`, `accounting.py:678` | `clock.Clock` |
| `uuid4()` for invocation id, claim token, request id; `os.urandom` nonce | `accounting.py:221`, `idempotency_store.py:121,217`, `request_context.py:29` | an `Entropy` port filled in `cmd/gatewayd` with `crypto/rand`; tests inject a counter |
| Retry sleeps inside the request (`asyncio.sleep` up to 60 s, bounded by the route deadline) | `executor.py:626-673` | `clock.After` in a `select` with the request context; no timer outlives the request |
| Canary sampling is a hash of the request messages, so one request maps to one route | `executor.py:480-500` | policy plane decides; this lane uses the plan it is given and never re-resolves mid-request |
| Rate cards and cache policies loaded lazily and cached | `accounting.py:1017,1088`, `cache_policy.py:23` | policy plane, at start-up |
| Vertex access token cache, cached-content handles, embedding dedupe cache (per process) | `providers.py:395-437`, `vertex_cache.py`, `vertex_embedding_cache.py` | Vertex slice, not coded. They are caches only: a miss costs latency or a cache write, never a second charge for a keyed call (Vertex is not a keyed provider, `idempotency.py:36`) |
| Order of dict iteration decides `property_orders` in the fingerprint | `idempotency_request.py:39-84` | an order-preserving JSON reader in `rules`; proven by vectors |
| Metrics label sets grown at run time (`_spend_lane_ids`) | `metrics.py:591` | closed label types declared up front |

## Crash and race table

"Durable" is what is in Firestore at that instant. The provider is always the other side: it may have accepted and charged, and the gateway learns that only from its response.

| # | Where it dies or interleaves | Durable | Who finishes | What a retry sees | Concurrent account deletion |
| --- | --- | --- | --- | --- | --- |
| 1 | Keyed: before the claim transaction commits | nothing | nobody needs to | a clean first attempt | marker blocks: `403 idempotency_owner_unavailable`, no claim, no dispatch |
| 2 | Keyed: after the claim commits, before the provider request is sent | claim `pending` | nobody can (the token died with the process) | `409 pending` for 5 min, then `409 indeterminate` for 30 d. Held, not re-dispatched. Counted `stalled` (`omi_gateway_claims_total{outcome="stalled_seen"}` on each such read) | the claim sits under `users/{uid}` and is erased with the account |
| 3 | Keyed: **after the provider accepted, before settle commits** (crash, deploy, OOM) | claim `pending`; the provider may have charged | nobody: the result is lost with the process | the same as row 2. The absence of a result is **not** treated as "not charged": the key is never dispatched again. The caller's own recovery (`Recover`) reads `ErrNotCommitted` and fails the step rather than paying twice. The paid call is unrecorded in the ledger; the stalled claim is the evidence, and reconciliation against the provider invoice is the backstop | as row 2 |
| 4 | Keyed: settle transaction fails (Firestore down, contention exhausted) after a provider success | claim `pending` | nobody | client gets `503 idempotency_store_unavailable` and **no completion**; a retry is row 2. The paid result is withheld rather than delivered unrecorded | marker appeared: settle is refused by the fence, client gets `403 idempotency_owner_unavailable`, nothing written (D1) |
| 5 | Keyed: two concurrent POSTs, same key, same body | one claim | the creator | the loser's transaction sees the claim (`ErrExists` on create is re-read): `409 pending`. One provider call (case `gateway-keyed-concurrent-one-dispatch`, asserted by the fake provider's call count) | n/a |
| 6 | Keyed: two concurrent POSTs, same key, different body | one claim | the creator | the loser: `409 conflict` | n/a |
| 7 | Keyed: settle races a second settle for the same claim (cannot happen from one token; guarded anyway) | first commit wins | — | the second sees `state != pending`: `409 indeterminate`, writes nothing | n/a |
| 8 | Keyed: provider returns a definite 4xx (bad request, BYOK auth, BYOK throttle) | after settle: `committed` with that status | — | the stored 4xx is replayed for 24 h. Parity with Python; see Proposals P1 | n/a |
| 9 | Keyed: provider 5xx, timeout or transport failure | after settle: `indeterminate` | — | `409 indeterminate`; never re-dispatched under this key | n/a |
| 10 | Unkeyed, non-streaming: crash after the provider answered, before the ledger write | nothing | nobody | the client's retry is a new invocation and a second paid call (the unkeyed contract; callers that must not pay twice use the keyed route) | — |
| 11 | Unkeyed: response flushed, then the ledger write fails or times out (sink unavailable) | nothing | nobody | not visible to the client. Counted `omi_gateway_accounting_total{delivery="failed"}`; one in-request retry inside the write deadline; no background queue, so no unbounded memory and no silent drop class | — |
| 12 | **Deletion marker appears between admission and the ledger write** (SCA-4851) | no attempt, no rollup | — | the fence inside the write's own transaction refuses; counted `delivery="account_deleted"`; the response already sent stands (case `gateway-accounting-refused-for-deleting-account`, asserted on `firestore_after`) | this row |
| 13 | Streaming: client disconnects mid-stream | — | the handler's `finally` | the provider stream is closed (the call is cancelled upstream); one attempt is written with `outcome=cancelled`, `usage_status=indeterminate`, `cost_status=indeterminate`. The call **is** recorded; its cost is unknown, never assumed zero | fence as row 12 |
| 14 | Streaming: provider times out or fails **after** partial output | — | the handler | no fallback after the first byte (the client already holds a prefix): the stream ends without `[DONE]`; one attempt `outcome=error`, `error_class=<class>_midstream`, usage indeterminate | as row 12 |
| 15 | Streaming: provider fails **before** the first chunk | — | the executor | fallback to the next ref if the policy allows; each failed ref is its own recorded attempt (`indeterminate` usage) | as row 12 |
| 16 | Retry loop: the request deadline passes while sleeping before a retry | attempts so far are in memory | the handler | `502 provider_failure` / `timeout_before_output`; every attempt made is written in one transaction | as row 12 |
| 17 | Server shutdown during a provider call | — | drain: in-flight requests finish inside the shell's shutdown deadline, including `Settle` | after the deadline the process dies: rows 3 or 10 | — |
| 18 | Config change between two calls of one request | — | — | impossible: one snapshot per request | — |
| 19 | Ledger write retried after an ambiguous commit | attempt may exist | the in-request retry | `ErrExists` on the deterministic attempt id is `duplicate`, not an error and not a second rollup increment (create and increment are one transaction) | — |

## Departures from Python

Shared departures this unit instantiates: D1, D2, D3, D6, D7, D9, D10 of the contracts. Unit departures are `G1` to `G5`.

| Id | Python | Go | Why it is healthier | Case |
| --- | --- | --- | --- | --- |
| D7 | The keyed route makes one provider call per key (`openai_compatible.py:220`, `idempotency_store.py:137-158`). This is already Python's behaviour on the keyed route; the unkeyed routes repeat the call on a client retry | The same on the keyed route, asserted from outside by counting calls on the fake provider. Unkeyed routes are unchanged (they refuse a key, `openai_compatible.py:109`) | The assertion did not exist as a black-box case | `gateway-keyed-replay-one-dispatch`, `gateway-keyed-concurrent-one-dispatch` |
| D1 / SCA-4851 | Attributed ledger writes are fenced (`llm_gateway_accounting.py:127-137`); unattributed ones are not, and the fence is opted into per call site (`accounting_sink.py:68`) | Every write for an owner goes through `docstore.Fenced`; there is no unfenced path for an attributed write to take | The fence is the store's, not the caller's | `gateway-accounting-refused-for-deleting-account` |
| D3 | Unhandled failures are `500 {"detail":"internal server error"}` with a free-form log line (`main.py:57-68`); error classes are strings assembled at call sites (`openai_compatible.py:832`) | Every response carries one declared `Reason`; `unknown` is alertable; the wire body is unchanged | Closed sets | `gateway-injected-fault-is-unknown-500` |
| D2 | Ledger writes are background tasks that outlive the request, bounded at 1,000 pending with a `dropped` outcome (`accounting_sink.py:23-41`) | The write is part of the request. As built it runs before the response is returned (the shell has no after-flush hook yet, `requests/apix-gateway-shell.md`); the keyed route writes it in the settle transaction | No drop class, no work lost on a graceful shutdown beyond the drain deadline, back-pressure is the request itself | `gateway-chat-success-writes-one-attempt` (the attempt is present when the response returns, with no quiesce wait) |
| G1 | On the keyed route the result is settled in one transaction and the ledger attempt is written later by the background sink under a random id (`idempotency.py:184-203`, `openai_compatible.py:162-164`) | One transaction commits the sealed result, the claim state, the attempt and the rollup. A keyed result is delivered only if its attempt is recorded | "Paid result committed" and "paid call recorded" cannot disagree; two fewer reads and one fewer transaction | `gateway-keyed-first-post-commits-result-and-attempt` |
| G2 | `users/{uid}` is read twice outside the ledger transaction (`llm_gateway_accounting.py:98-100`) | Read once, inside it | One read fewer per attributed attempt; tier and plan come from one snapshot | cost counters of `gateway-chat-success-writes-one-attempt` |
| G3 | N attempts of one request are N concurrent transactions (`accounting_sink.py:59`) | One transaction for the trace | All attempts of a request are recorded or none; the rollup increments once per attempt in the same commit | `gateway-chat-retry-then-success-writes-two-attempts` |
| G4 | `LLM_GATEWAY_EXPOSE_PROVIDER_ERROR_DETAILS=true` puts sanitised provider error text into the client-visible message (`executor.py:1332-1339`, `providers.py:1355-1359`) | Not ported: the message is always `provider request failed: <class>` | Remote text never reaches a response or a log (pattern 8). The flag is absent from the prod values file (dev sets it) | `gateway-provider-4xx-message-is-bounded` |
| G5 | Uid shape is checked where a document is addressed (`idempotency_store.py:55-56`, `llm_gateway_accounting.py:86-87`); `auth.py:81-87` checks presence and length | A uid that cannot be a document id (`/`, `\`, `.`, `..`, `__x__`) is refused at the boundary as `403 invalid service caller` | One place decides what an owner id is; the ledger never sees one it cannot fence | `gateway-auth-uid-not-a-document-id` |

Not departures (parity required): every status code and body above, header names, the claim and result documents, the fingerprint and sealing bytes, the attempt document fields this lane writes.

### Proposals (not implemented; for the captain)

- **P1.** A definite provider refusal on a keyed call (the provider's own HTTP 429 or 4xx, received before any output) leaves the key unusable or pinned to the refusal: Python settles `committed` for a mapped 4xx (replayed for 24 h, `idempotency.py:178-183`) and `indeterminate` for a mapped 5xx such as the managed 429 that maps to 502 (`openai_compatible.py:416-434`). The custody rule allows release on the producer's own definitive refusal. Go proposal: a refusal with an upstream status in `{429}` and no usage releases the claim (delete, so the same key may dispatch again). Not implemented because it changes what a stored key means for both runtimes during a ramp. Case authored for it: `gateway-keyed-managed-429-proposal`.
- **P2.** Embeddings are unkeyed (SCA-7475 is a caller-side loss on a transient connect timeout). An `Idempotency-Key` on `/v1/embeddings` would let the caller retry safely. Not in Python; not implemented.

## Subtract

| Python | Evidence | Go |
| --- | --- | --- |
| `LLM_GATEWAY_EXPOSE_PROVIDER_ERROR_DETAILS` and `utils.log_sanitizer` in the gateway | absent from `charts/llm-gateway/prod_omi_llm_gateway_values.yaml`; declared only in the dev values (`dev_omi_llm_gateway_values.yaml:152`); default off (`providers.py:1362`) | not ported (G4). Dev loses provider error text in responses; the upstream status stays in the closed failure class |
| `build_key_reference_credential_context`, `CredentialSource.INTERNAL_KEY_REFERENCE` | `git grep build_key_reference_credential_context origin/main -- backend` finds the definition and tests only; no router builds it (`openai_compatible.py:363-367` builds the other two) | the closed credential-source type has two values; the third is named in a comment as unused |
| `FakeChatCompletionProvider` in the serving module (`providers.py:1156-1215`) | test double living in production code | a fake provider in `adapters/gatewayproviders` test support, never constructed by `cmd/gatewayd` |
| `gateway/notes_result_sweep.py` | "dormant" in its own docstring; runs only when `LLM_GATEWAY_NOTES_RESULT_SWEEP_ENABLED=on`, which no values file sets; no importer in `llm_gateway/` | not ported; when notes v2 is ported it becomes a job kind (D8), not a script |
| `LEGACY_SERVICE_TOKEN_ENV_VAR` fallback (`auth.py:19`) | still read as a fallback; prod sets only `OMI_LLM_GATEWAY_SERVICE_TOKEN` | **kept** (one config field), because local dev uses it. Listed here so it is a decision, not an accident |
| Background accounting queue, `drain_accounting_persistence_tasks`, `LLM_GATEWAY_ACCOUNTING_MAX_PENDING_TRACES` | superseded by D2 | not ported |
| `FirestoreTierMiddleware` | request-scoped client selection for a process that shares code with the backend | not ported |

## Decision

### Shape A (chosen): one API family, one executor inside it, three adapters

```
internal/api/gateway/            unit: types.go, reasons.go, ports.go, service.go (auth, reply),
                                 embeddings.go, chat.go, keyed.go, executor.go, accounting.go
internal/api/gateway/rules/      auth, requestid, errors (shape and status), keyed protocol state,
                                 canonical JSON and fingerprint input, usage parsing, event building,
                                 backoff, sse
internal/adapters/gatewayproviders/   OpenAI-compatible HTTP client, SSE reader, fake provider
internal/adapters/gatewaystore/       claims, sealed results, ledger over docstore
internal/adapters/gatewaypolicybridge/ Resolver port -> internal/gatewaypolicy (gp-10)
cmd/gatewayd/                    main.go, config.go, mount_<surface>.go
```

Types (no JSON tags outside `wire.go`):

- `Caller{Name, UserUID, TenantID, UsageFeature, AppPlatform, ProductLane, ClientPlatform}`: what authentication established.
- `Credentials{Mode (closed: OmiPaid, BYOK), Source (closed: OmiManaged, ServiceForwardedBYOK), keys}`; keys have no `String` and never leave the provider adapter call.
- `Plan` (from the `Resolver` port): lane id, serving route id, ordered `ProviderRef`s, per-ref attempt bound, request deadline, the finished provider request per ref, and two pure predicates `MayTryNext(ref, FailureClass)` and `LastKnownGood(FailureClass)`.
- `FailureClass`, `ErrorCode`, `UsageStatus`, `CostStatus`, `CacheStatus`, `ClaimState`, `Outcome`: closed named types with exhaustive switches.
- `Attempt`, `Usage`, `Event`: the ledger record.
- `Reply{Status, Header, Body, Stream, Settle, Reason}`: what a handler returns. `unit.go` turns it into `apix.Output`.

Ports (each at most six methods):

```go
type Resolver interface {            // pure; no context
    Chat(body rules.Object) (Plan, *Rejection)
    Embedding(body rules.Object) (EmbeddingPlan, *Rejection)
    Price(provider, model string, u Usage, s UsageStatus, payer Payer, trafficType string) Priced
}
type Providers interface {
    Chat(ctx context.Context, call Call, ref ProviderRef, req ProviderRequest, cred Credentials, timeout time.Duration) (Completion, *ProviderFault)
    Embed(ctx context.Context, call Call, ref ProviderRef, req EmbeddingRequest, cred Credentials, timeout time.Duration) (Embeddings, *ProviderFault)
    StreamChat(ctx context.Context, call Call, ref ProviderRef, req ProviderRequest, cred Credentials, timeout time.Duration) (Stream, *ProviderFault)
}
type Operations interface {
    Claim(ctx context.Context, call Call, op Operation, canonical []byte) (ClaimResult, error)
    Lookup(ctx context.Context, call Call, op Operation) (Stored, error)
    Settle(ctx context.Context, call Call, op Operation, token string, result *Stored, events []Event) error
}
type Ledger interface {
    Record(ctx context.Context, call Call, owner string, events []Event) (Delivery, error)
}
type Entropy interface { UUID() string }
```

`Call` is `apix.Call`. Until `internal/platform/apix` is on `go-port/integration`, the family declares the two methods it uses (`Err() error`, `Tenant() string`) as a local interface with a `CLEANUP-NOTE`; the swap is one line.

### As built (2026-12-10, slices 1 and 2)

The sketch above was written before `internal/platform/apix` existed. What is in the tree differs in these ways; the code and the package READMEs are the reference.

- Files: `unit.go` (routes, policies, reply helpers), `request.go` (service auth, credentials, request id), `chat.go` (chat and embeddings), `keyed.go`, `execute.go` (executor, pricing, ledger hand-off), `types.go`, `ports.go`, `reasons.go`. There is no `wire.go`: bodies are passed through as order-preserving `rules.Value`, never re-modelled.
- Ports take `apix.Call` (the real sealed type). `Resolver` returns data-only plans (`ChatPlan`, `PlanRoute`, `Step` with the finished provider request and the failure classes after which the next step may be tried); there are no predicate callbacks. `Providers` has `Known`, `Chat`, `Embed` (no `StreamChat` yet). `Operations.Settle` returns whether the result was committed. `Ledger.Record` returns a `Delivery`. `Entropy` also supplies the backoff jitter. `Observer` counts outcomes by route and reason and ledger deliveries.
- Service authentication is `apix.AuthSignedToken` with `Route.Verify`: the closed auth-class set has no service-token class. The tenant of the call is the asserted user. The shell's deletion gate is `GateNone`; the unit's own writes are fenced.
- A handler returns `apix.Output` with a `gateway.Body` (finished bytes). Gateway error bodies are `{"error":…}`, not `{"detail":…}`, so they are outputs, not `*apix.Error`; the reason is reported through `Observer` until the shell can carry one on an output.
- The unkeyed ledger write runs before the response is returned. An attempt with no owner is counted (`unowned_unsupported`) and not written: the fenced store has no unowned write (`requests/docstore-create-unowned.md`).
- A request with a proactivity envelope, and a streaming request, are refused (`capability_not_supported`) rather than served without their budget or stream.
- The apix shell is type stubs only (`Server.Mount` returns "not built yet"), so `cmd/gatewayd` builds and wires but does not serve. End-to-end tests serve the unit through a test-only front in `cmd/gatewayd/shell_test.go`.
- The policy plane (gp-10) is not on the integration branch: `gatewaypolicybridge.Unavailable` refuses every request; tests use the table resolver `internal/api/gateway/gatewaytest`.
- The settle transaction writes the attempts whatever it decides about the claim (commit, hold, lost, expired), so a paid attempt is recorded even when its result cannot be kept.

### Shape B (rejected): split the executor and the ledger into their own families

`internal/gatewayexec` and `internal/gatewayledger` as separate packages, with the API family calling them. Rejected: the contracts say one unit, one directory, and nothing else calls the executor. The split would add two port layers with one implementation each and move the crash table across three packages. If a second consumer appears (a batch embeddings job), the executor moves then.

### Where the ledger write runs: three options

| Option | Latency added to the client | Loss on crash | Loss on overload | Chosen |
| --- | --- | --- | --- | --- |
| Before the response | one transaction (tens of ms) on every call, including embeddings | none after commit | none | for keyed routes (the settle transaction is already there) |
| After the body is flushed, inside the request (`Reply.Settle`) | none | the window between flush and commit | none (back-pressure) | for unkeyed routes |
| Background task set (Python) | none | everything pending | `dropped` | no |

`Settle` needs two things from the shell that the contracts do not state: a hook that runs after the body is written, and a capability whose `Err()` does not turn non-nil just because the client disconnected (row 13 must still write). Both are in `requests/apix-gateway-shell.md`. If the shell cannot offer them, `unit.go` runs `Settle` before returning the `Output`: correct, slower.

### Policy boundary

The policy plane (lane `gp-10`, `internal/gatewaypolicy`) owns config, lane resolution, request validation, fallback eligibility, output budgets, cache policy and price arithmetic. This lane reaches it through `Resolver` only. `adapters/gatewaypolicybridge` is the one place that imports it. Until that branch is on `go-port/integration`, tests use a table-driven `Resolver` and the bridge is a documented stub.

## Slice plan

Each slice ends green (build, vet, tests on the emulator).

| Slice | Content | State in this lane |
| --- | --- | --- |
| 1 | `/health`, `/ready`, service auth, request id, `POST /v1/embeddings` on the OpenAI-compatible provider, ledger write | done: unit, emulator and loopback tests. `/metrics` is the shell's (request filed) |
| 2 | `POST /v1/chat/completions` non-streaming, `POST` and `GET /v1/chat/completions/operations`, idempotency, G1 settle, retries and in-route fallback through the plan | done: unit, emulator and loopback tests, consumer-contract test with the existing Go client |
| 3 | SSE streaming on the OpenAI-compatible provider | rules (decoder, terminal classification) coded; handler not done |
| 4 | `POST /v1/messages` (Anthropic pass-through, streaming) | not done |
| 5 | Vertex Gemini provider, wire translation, caches, provisioned-throughput ladder | not done |
| 6 | Notes v2 operations (single-document claim, daily usage) | not done |
| 7 | Images, systemone, proactivity budget, Flex-first and background Flex, margin attribution header | not done |
| 8 | Usage-units shadow annotation on the attempt and the rollup | not done; needs a port of `database/usage_units.py` |

ETA: 9 hours for slices 1 and 2 with their rules, adapters, tests and corpus halves; about 70 hours for the whole service (slices 3 to 8, of which Vertex is roughly half).
