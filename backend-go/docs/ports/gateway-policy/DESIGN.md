DESIGN: The LLM gateway's policy plane (which lane and route serve a call, what may fall back to what, what a call may cost, how it is cached) becomes pure Go functions over one immutable, start-up-validated configuration snapshot, proven against the Python functions by vectors.

Unit `gateway-policy`, lane `gp-10-gateway-policy`. Staged draft: nothing here serves.

Read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the brief was written at
`325ade58b06`). Every `path:line` below is at that commit, relative to `backend/`.

## Python behaviour being replaced

The gateway is the `llm-gateway` deployable (`llm_gateway/main.py`). This unit replaces only
its decisions. The HTTP surface, provider calls, ledger writes and metrics belong to
`gp-11-gateway-http`.

**Configuration.** `load_gateway_config` (`llm_gateway/gateway/config_loader.py:58-102`) builds
one `GatewayConfig` from three YAML files plus lanes generated in code:

| Source | Lines | Produces at this commit |
| --- | --- | --- |
| `lanes.yaml`, `route_artifacts.yaml`, `feature_bundles.yaml` | `config_loader.py:62-64` | 2 lanes, 4 routes, 4 bundles |
| every configured feature in `utils/llm/model_config.py` plus four v3 features, with `generated_route_overrides.yaml` applied | `config_loader.py:245-329` | one lane and route per feature |
| desktop Gemini anchors from `utils/llm/vertex_pt_routing.py` plus a Luna lane | `config_loader.py:332-418` | 6 lanes |
| embeddings | `config_loader.py:421-491` | 2 lanes |
| Jev decision models | `config_loader.py:494-560` | 2 lanes |
| Dream | `llm_gateway/gateway/dream_lanes.py:15-65` | 2 lanes |

Loaded with `prod_mode=True` in the venv of this worktree: **69 lanes, 71 route artifacts, 59
feature bundles**; 65 chat lanes, 2 embedding, 2 systemone; 70 routes `active`, 1 `shadow`
(`route.chat_structured.2026_06_27.001`); one lane whose active route differs from its
last-known-good (`omi:auto:chat-structured`); six routes with a fallback provider (five desktop
Gemini routes and the shadow route), all to `openai/gpt-6-luna`; no route sets `output_budget`.

It is loaded once per process behind `lru_cache` (`llm_gateway/routers/dependencies.py:14-16`).
Two more files load lazily on first use, each behind its own `lru_cache`: cache policies
(`cache_policy.py:23-34`) and rate cards (`accounting.py:1017-1065`, `1088-1115`).

**Production switches** (`charts/llm-gateway/prod_omi_llm_gateway_values.yaml`):
`OMI_LLM_GATEWAY_PROD=true` (115), `OMI_VERTEX_RESERVATION_STATES={"gemini-2.5-flash":"inactive"}`
(113-114), `LLM_GATEWAY_BACKGROUND_OUTLINE_FLEX=off` (73-74), `LLM_GATEWAY_ACCOUNTING_ENABLED=true`
(181), `DREAM_ON_DEMAND_ENABLED=true` (188). Not set in the chart, so the code default applies:
`LLM_GATEWAY_FLEX_FIRST_LANES`, `LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS`,
`LLM_GATEWAY_BACKGROUND_FLEX_RETRY`, `LLM_GATEWAY_OUTLINE_EXPLICIT_CACHE`, `OMI_VERTEX_PT_MODEL`.
I read the chart only; I did not read the running revision or the runtime overlay the chart
comment at line 70 mentions.

### 1. Resolver: decision table

Inputs: the snapshot, the request's `model`, the request body, the surface the request arrived
on. Output: a resolved lane with its active and last-known-good routes, or one rejection.
The first matching row wins.

Chat completions (`resolver.py:67-106`):

| # | Condition | Outcome (`code`, failure class, `param`) | Lines |
| --- | --- | --- | --- |
| R1 | `model` missing, not a string, or blank | `invalid_request`, none, `model` | 71-73 |
| R2 | `model` (trimmed) does not start with `omi:auto:` | `unsupported_model`, none, `model` | 96-99 |
| R3 | no lane with that id | `model_not_found`, none, `model` | 101-103 |
| R4 | lane surface is not `openai.chat_completions` | `capability_not_supported`, `capability_mismatch`, `model` | 104-105 |
| R5 | request fails validation (section 2) | the validator's rejection | 76 |
| R6 | active or last-known-good route id is not configured | `invalid_route_config`, `invalid_config` | 77-78, 178-182 |
| R7 | a route's lane id, surface, capabilities or credential mode differs from the lane's | `invalid_route_config`, `invalid_config` | 80-81, 185-194 |
| R8 | Dream lane: `google` is not an object | `invalid_request`, none, `google` | `dream_lanes.py:87-89` |
| R9 | Dream lane: `google.dream_capacity_mode` not `reserved` or `on_demand` (absent means `reserved`) | `invalid_request`, none, `google.dream_capacity_mode` | `dream_lanes.py:90-92` |
| R10 | Dream lane: mode `on_demand` and (`google.dream_owner_allowlisted` is not `true` or `DREAM_ON_DEMAND_ENABLED` is off) | `invalid_request`, none, `google` | `dream_lanes.py:93-97` |
| R11 | otherwise | resolved: lane, active route, last-known-good route; on a Dream lane both routes carry the capacity mode | 83-92, `dream_lanes.py:98-105` |

Embeddings (`resolver.py:109-132`): R1, R2, R3, then R4 with `openai.embeddings`, then the
embedding validator, then R6 and R7 for the active route only. Systemone
(`resolver.py:135-153`): the systemone validator runs **first** (so a malformed body wins over
an unknown lane), then R2, R3, R4 with `openrouter.systemone`, R6, R7 for the active route.

Serving-route selection, chat only (`executor.py:419-500`):

| # | Active route rollout | Outcome | Lines |
| --- | --- | --- | --- |
| S1 | `shadow` or `disabled` | serve last-known-good, class `lkg` | 473-474, 437, 449-450 |
| S2 | `canary`, percent below 100 | bucket in `[0,100)` from SHA-256 of `{"messages":…,"route_artifact_id":…}` (sorted keys, compact, ASCII-escaped); `bucket < percent` serves active with class `canary`, else last-known-good with class `lkg` | 475-476, 480-500, 451-452 |
| S3 | `canary` at 100, or `active` | serve active when percent > 0; class `canary` or `active` | 477, 451-453 |
| S4 | Dream lane and the active route is not eligible under S1-S3 | rejection `provider_failure`, `reserved_capacity_unavailable` (no last-known-good for Dream) | 429-434 |
| S5 | Dream lane: primary is not `gemini`/the Dream model, or the capacity mode and `reserved_capacity_only` disagree | rejection `provider_failure`, `reserved_capacity_unavailable` | 148-158 |

Credential check before any attempt (`executor.py:1269-1282`): a service-forwarded BYOK
context on a route whose policy allows BYOK-to-Omi-paid fallback is `invalid_route_config`; any
other context whose mode differs from the route's is `invalid_route_config`.

### 2. Request validation

Chat (`validator.py:88-112`, in this order): `model` required (92-94); `stream: true` on a lane
without streaming, `tools` present on a lane without tools, `tool_choice` other than null or
`"none"` on a lane without tools are `capability_not_supported` (96-101); messages must be a
non-empty list of objects with a non-empty string `role`; missing or null `content` is filled
with `""` for `assistant` and rejected otherwise (233-255); content is a string or a non-empty
list of text, `image_url` or `file` parts, else `capability_not_supported` (258-306); a
`prompt_cache_breakpoint` on a text part must equal `{"mode":"explicit"}` (294-295, 421-426);
`response_format` rules (309-359); unknown top-level parameters are `invalid_request` naming the
first in sorted order (363-368); `max_tokens` and `max_completion_tokens` must be positive
integers and equal when both are present (429-444); `prompt_cache_options` must equal
`{"mode":"explicit","ttl":"30m"}` (411-418); `reasoning_effort` must be one of seven values
(383-394); `service_tier` must be `flex` and only on three named lanes (397-408).

Embeddings (`validator.py:115-154`) and systemone (`validator.py:157-230`) are ported rule for
rule: input count 1 to 2048, state at most 96,000 characters, at most 16 questions, question
types `noul`, `choice` (2 to 255 options), `score` (2 to 10 rungs).

### 3. Failure classes and their fallback rule

Thirteen classes (`schemas.py:55-68`). Three questions are asked of a failure, each with its own
rule:

- **Retry the same provider** (`executor.py:503-509`, `960-961`): only `timeout_before_output`,
  `provider_429_omi_paid`, `provider_5xx_omi_paid`, up to the route's `retry.max_attempts`
  (1 on every route at this commit; forced to 1 on Dream, `executor.py:821`).
- **Try the route's next provider** (`reserved_fallback.py:27-42`): `provider_invalid_request`
  only when the route is Omi-paid, the failed provider is the route's primary, it is `gemini`,
  the route is reserved-capacity-only, its fallbacks are exactly `[openai/gpt-6-luna]`, and
  both the route's and the credential policy's lists allow it. Every other class: the
  last-known-good rule below, applied to the same route.
- **Fall back to the last-known-good route** (`resolver.py:156-175`): never on a Dream lane;
  never when active and last-known-good are the same artifact; never for the eight classes in
  `NEVER_LKG_FAILURE_CLASSES` (`resolver.py:27-38`) or a BYOK class (`credentials.py:16-24`);
  never when the class is in the route's `never_fallback_on`; otherwise only when it is in the
  route's `fallback_on`.

| Failure class | Retry same provider | Next provider in route | Last-known-good |
| --- | --- | --- | --- |
| `timeout_before_output` | yes | if in route `fallback_on` | if in route `fallback_on` |
| `provider_429_omi_paid` | yes, after backoff | if in route `fallback_on` | if in route `fallback_on` |
| `provider_5xx_omi_paid` | yes | if in route `fallback_on` | if in route `fallback_on` |
| `provider_402_omi_paid` | no | if in route `fallback_on` (no route lists it) | same |
| `reserved_capacity_unavailable` | no | if in route `fallback_on` (the five desktop Gemini routes) | same |
| `provider_invalid_request` | no | only the reserved Gemini to Luna exception | never |
| `capability_mismatch`, `invalid_config` | no | never | never |
| `byok_auth`, `byok_quota`, `byok_rate_limit`, `byok_unsupported_provider`, `missing_byok_key` | no | never | never |

Also: a non-streaming request with a provider-attempt cap (`max_provider_attempts`, set for
live-title, Dream, single-dispatch Flex and proactivity attempts, `executor.py:142-161`) never
tries a second provider or the last-known-good route (`executor.py:210-211`, `768`). A
streaming request tries the next provider only before the first non-empty chunk and never uses
the last-known-good route (`llm_gateway/routers/openai_compatible.py:597-685`). A success after
a failure counts as an actual fallback only across routes or when the succeeding provider or
model differs from every failed one (`executor.py:740-746`). Provider failures map to error
codes by class and credential mode (`executor.py:1298-1329`).

### 4. Budgets and their edges

| Budget | Rule | Edge | Lines |
| --- | --- | --- | --- |
| Output cap | caller's `max_completion_tokens`, else `max_tokens`, else the route's `output_budget`, else none | a boolean is not an integer; the caller always wins | `output_budget.py:18-63` |
| Output and completion size buckets | first upper bound that is `>=` the value | above the last bound is `gt_8192` / `gt_16384`; absent is `none` / `unknown` | `output_budget.py:38-53` |
| Request deadline | the route's `timeouts.request_ms`, lowered to the caller's background budget when that is in `(0, 110000]` | at or past the deadline the attempt is `timeout_before_output` without a provider call | `executor.py:164-169`, `852-857` |
| 429 backoff | seconds-form `Retry-After` when present, else `2·2^(attempt-1)` plus jitter in `[0,1]`; capped at 60 s and at the remaining budget | no remaining budget means no sleep; exponent capped at 16 | `executor.py:631-654` |
| Flex-first attempt | applies to OpenAI primaries on the flex-first lanes, Omi-paid, no attempt cap, no caller `service_tier`, no tools; timeout is the lane cap (15 s, 10 s, default 10 s), at most half the remaining budget, at least 1 ms | `LLM_GATEWAY_FLEX_FIRST_LANES` in `off/none/false/0/""` disables it | `executor.py:536-576` |
| Background Flex | scoped lanes, a caller budget in range, Luna primary, not streaming, no tools; Flex gets the budget minus a per-lane Standard reserve (40, 24, 42 s, default 45 s); a Flex attempt needs 12 s; at most 2 Flex attempts | a timed-out Flex attempt ends the request (usage is unknown, so Standard is not also paid for) | `executor.py:165-181`, `581-613`, `843-959` |
| Proactivity envelope | worst-case micro-USD `ceil((bytes+4096)·max(input rate, cache-write rate) + max_output·output rate, per 1e6)` | producer registry is empty at this commit: see Subtract | `proactivity_budget.py:87-153` |
| Embedding inputs, systemone state and questions | section 2 | | `validator.py:30-50` |

### 5. Cost formula

All arithmetic is already integer micro-USD in Python (`accounting.py:906-1014`); no float
enters the estimate. Order of checks in `_estimate_cost`:

1. payer `byok`: status `not_omi_cost`, cost 0 (915-916).
2. usage status `indeterminate`: status `indeterminate`, no cost (917-918).
3. no usage: `unpriced`, `provider_did_not_report_usage` (919-920).
4. image units: `count × micro_usd_per_image` from the card for provider, model, size and
   quality; no card is `unpriced` (921-935).
5. any other non-token unit: `unpriced` (936-937).
6. no rate card for provider and model on the date: `unpriced`, `rate_card_missing` (938-940).
   The card in effect is the one with the latest `effective_from` not after the date; a card
   with no date counts as earliest (1068-1085).
7. cache operation usage incomplete, or storage reported with no storage rate: `unpriced`
   (941-944).
8. tier: long-context rates apply to the whole request when
   `uncached + cached + cache_write > long_context_threshold_tokens` (strictly greater) and the
   card has a long-context input rate (271-296, 954-955).
9. cache-write tokens with no write rate for their TTL, or a `mixed` TTL: `unpriced` (956-960).
10. `numerator = uncached·input + cached·cached_input + billable_output·output + cache_write·write_rate`
    where billable output adds reasoning tokens unless the provider already includes them
    (73-79, 962-968).
11. OpenAI `flex` traffic: `numerator // 2`; the savings numerator is halved toward zero
    (988-993).
12. storage: `numerator += ceil(token_seconds × storage_rate / 3600)` (996-1000).
13. `cost = round_half_up(numerator / 1e6)`, symmetric for a negative savings figure
    (1001-1009).

Per provider family, the difference is only how usage is normalised before step 1:

| Family | Prompt tokens | Cached | Cache write | Output | Lines |
| --- | --- | --- | --- | --- | --- |
| OpenAI-compatible | `prompt_tokens` (or `input_tokens`) | `prompt_tokens_details.cached_tokens`, capped at prompt | `cache_write_tokens`, TTL `30m`; uncached = prompt − cached − write | `completion_tokens`, which already includes reasoning | 824-856 |
| Vertex Gemini | `promptTokenCount` | `cachedContentTokenCount`, capped at prompt | none in usage (cache receipts add it) | `candidatesTokenCount` plus `thoughtsTokenCount` | 505-570 |
| Anthropic | `input_tokens + cache_read_input_tokens` | `cache_read_input_tokens` | `cache_creation_input_tokens`, TTL from the request (`5m`, `1h`, `mixed`) | `output_tokens` | 573-622, 665-669 |

A token count that is a boolean or not a number is 0; a negative is 0; a float is truncated
(1136-1143).

### 6. Cache policy

`lane_cache_policy` (`cache_policy.py:37-50`) returns `explicit`, `implicit` or `off` by the
first match of: provider's lane entry, provider's prefix entries in file order, lane entry,
prefix entries in file order, default. `apply_lane_cache_policy` (`cache_policy.py:92-134`) then:
turns `explicit` into `implicit` on the outline lane when its kill switch is off; picks the
prefix boundary (a marked part wins, else the leading system messages, plus the first user
message on seed lanes); estimates prefix tokens as serialized characters divided by 4; and, only
for OpenAI models that keep explicit-cache fields, either strips markers (`off`), leaves a
caller's own choice alone, or sets explicit options and, when the estimate is at least 1024,
marks the prefix and derives the routing key. `provider_cache_request` (137-150) scopes the key
to the owner and removes it for ownerless requests.

### 7. Reserved-capacity (Vertex PT) policy

`vertex_pt_policy.py` delegates to `utils/llm/vertex_pt_routing.py` and
`config/vertex_reservations.py`. The decisions the gateway takes:

- Attempt plan (`vertex_pt_policy.py:73-100`): Dream serves the Dream model only, dedicated
  when the mode is `reserved` and shared when `on_demand`. Otherwise
  `managed_generation_action` (`vertex_pt_routing.py:682-698`): an anchor outside the five
  desktop anchors goes to Luna; the retiring model stays dedicated while its order is `active`,
  or `unknown` with the target not `active`; otherwise the lane's declared inactive destination
  (`vertex_reservations.py:114-143`): `refuse` becomes `capability_mismatch`, anything else
  `reserved_capacity_unavailable`, which the route's fallback turns into Luna.
- Cutover (`vertex_pt_routing.py:647-669`): observed inactivity of the old order, or a live
  moved order, cannot be reversed by an operator pin.
- Dispatch guard (`vertex_pt_policy.py:124-141`), run again at dispatch: no non-Dream request
  reaches a Gemini flash model once the old order is inactive or the target is active.
- Recovery (`vertex_pt_policy.py:186-200`): a dedicated attempt that fails with a capacity or
  model-unavailable signature (`vertex_pt_routing.py:452-497`) is
  `reserved_capacity_unavailable`; Dream treats a dedicated 429 the same way.
- 4xx classification (`vertex_pt_policy.py:212-228`) and on-demand rejection
  (`vertex_pt_policy.py:159-181`).

With the production switch above, the old order is `inactive`: every desktop Gemini lane
resolves to Luna (or refuses for `macos_legacy_tasks`), and only Dream reaches Gemini.

### What I could not read

The running revision's environment, the runtime overlay, live reservation evidence in Redis,
and any traffic. Nothing in this note is a production measurement.

## Reads

None. The Go unit reads no Firestore collection, Redis key, bucket, queue or network address.
Its only input from outside the request is the compiled configuration document, handed to it as
bytes by the binary at start-up.

Python today, for the same decisions: six YAML files and the modules named above at import or
first use; environment variables at call time (`dream_lanes.py:95`, `cache_policy.py:89`,
`executor.py:537`, `549`, `595`, `600`, `vertex_pt_policy.py:87-89`); the wall clock for the
rate-card date (`accounting.py:1081`). Reservation evidence (Redis, via
`utils/llm/vertex_reservation_state.py`) is read by the provider, not by the policy: the policy
receives states as a value in both runtimes.

## Writes

None. The ledger write (`llm_gateway_attempts`, `accounting_sink.py`) and the proactivity
reservation (`database/proactivity_budget.py`) are not in this unit.

## Cost per unit

Firestore reads and writes per request: 0 in Python's decision path and 0 in Go. Paid calls made
by this unit: 0. What it bounds is the paid calls others make per request: at most
`retry.max_attempts` per provider (1 today), at most `1 + len(fallbacks)` providers per route,
at most two routes (active, then last-known-good), at most 2 Flex attempts before Standard. The
Go rules return the same bounds; a vector asserts each.

CPU: Python re-validates route-versus-lane on every request (`resolver.py:80-81`); Go validates
once at load.

## The production number that would prove it

Not fetched. Two, both by shadow comparison on the same requests:

1. `llm_gateway_requests_total` split by `route_serving_class`, `fallback_used` and
   `fallback_reason`: the Go decision for each request equals the label Python recorded.
2. The `llm_gateway_attempts` ledger: `estimated_cost_micro_usd`, `cost_status`, `rate_card_id`
   and `cost_basis` recomputed by Go from each stored attempt's token fields equal the stored
   values, summed per provider, model and day. The target is zero differing attempts, not a
   tolerance.

## Implicit state

| Python state | Where | Go |
| --- | --- | --- |
| Three process-wide caches filled at different times: gateway config at first dependency use, cache policies and rate cards at first request that needs them. A bad cache-policy or rate-card file fails a request, not start-up; none reloads without a restart | `routers/dependencies.py:14-16`, `cache_policy.py:23`, `accounting.py:1017`, `1088` | One `Snapshot` built by `gatewaypolicy.Load` from one document. Load validates everything or returns an error; the binary holds the value and passes it down. No reload: a new configuration is a new deploy |
| Lanes exist only as the result of running Python (`model_config`, `vertex_pt_routing`, `jev_decisions`, `dream_lanes`) | `config_loader.py:245-560` | The exporter runs that Python once and commits the result. `export_config.py --check` fails when the committed document is stale |
| Lane-specific behaviour is keyed by lane-id literals spread over five modules | `dream_lanes.py:12`, `validator.py:400-404`, `executor.py:145`, `531-533`, `579-587`, `cache_policy.py:18`, `98` | Each is a named trait on the lane in the compiled document (`dream`, `service_tier_flex`, `single_attempt`, `flex_first_timeout_ms`, `background_flex_reserve_ms`, `cache_seed`, …). Rules read the trait, never an id |
| Environment read per call; an unparsable value silently falls back to the default | `executor.py:549-554`, `cache_policy.py:89`, `dream_lanes.py:95` | `ParseSwitches` once at start-up into a typed `Switches`; an unparsable value or an unknown lane name is an error |
| Dict iteration order decides which cache-policy prefix wins when two match | `cache_policy.py:42-49` | Prefixes are an ordered list in the document; the rule is "first in declared order" |
| Dict iteration order decides the `param` of a rejected systemone question | `validator.py:179-185` | Same order: the request's key order is kept by decoding the object token by token |
| The set of forwarded parameters is iterated from a frozenset | `validator.py:369` | Only membership matters for the decision; Go returns a sorted list |
| Canary bucket depends on Python's `json.dumps` byte form (key order, float repr, ASCII escapes) | `executor.py:489-499` | `pyjson.go` reproduces that byte form; vectors compare the bucket |
| Cache routing key depends on `json.dumps` with default separators | `cache_policy.py:131-134`, `143-145` | Same encoder, other separator option; vectors compare the key |
| Rate-card date is "today, UTC" read inside the function | `accounting.py:1081` | `at time.Time` parameter; the caller passes the attempt's time once |
| Jitter drawn from the global RNG | `executor.py:651-652` | `jitter` is a parameter; the caller draws it |
| Missing keys take defaults in several places: `translation=false`, `rollout.percent=0`, empty failure lists, `allow_byok_to_omi_paid_fallback=false`, `dream_capacity_mode=reserved`, rate-card rates default to **0** when missing or not an integer | `schemas.py:115`, `169`, `195-197`, `dream_lanes.py:90`, `accounting.py:1032-1034`, `1136-1143` | The exporter writes every field; Go's loader requires every field and refuses unknown ones. The request-level default (`dream_capacity_mode`) is kept and is in the decision table (R9) |
| Per-request reservation snapshot in a `ContextVar`, updated in place by a successful dedicated call; process-local `_model_unavailable_at` | `vertex_pt_policy.py:56-66`, `249`, `251-252` | Rules take `States` as a value and return the next value (`ObserveAttempt`). Who stores it is the provider adapter's contract (gp-11) |
| Process-local Vertex cache handles (up to 1024) that the `explicit` mode consults | `vertex_cache.py` (not in this unit) | Out of scope: the policy only says `explicit`, `implicit` or `off`. The handle map stays with the provider |

## Crash and race table

The unit holds no state and performs no I/O, so nothing of its own is durable. Each row says
what the caller must hold.

| Step | What can happen | Durable at that point | Who finishes | What a retry sees | Concurrent account deletion |
| --- | --- | --- | --- | --- | --- |
| Start-up `Load` | the document is invalid, stale, or names an unknown value | nothing | the deploy fails; the previous revision keeps serving | the same error | not involved |
| Two policy calls within one request (resolve, then serving route, then fallback) | Python: the config object is process-global and never reloads, so both calls agree by accident of there being no reload | nothing | — | Go: the request takes one `*Snapshot` and every rule receives it; a different snapshot cannot be mixed in because the rules take the resolved value, not the store | not involved |
| Process dies after the primary provider failed and before the fallback was tried | the failed attempt may or may not be in the ledger (best-effort write) | whatever the caller's idempotency store holds | the client's retry | a fresh decision from the same snapshot; without an idempotency key the paid attempt can repeat (unchanged from Python; D7 in the contracts is gp-11's) | not involved |
| Failure after part of a stream was sent | a fallback would send a second, different answer | the bytes already sent | nobody: the stream ends with an error | Go: `NextStep` takes the phase; `AfterOutput` is terminal for every failure class, by an exhaustive switch | not involved |
| Flex attempt timed out | usage is unknown; trying Standard could pay twice | nothing | the caller | terminal (`FlexTerminal`, decided by `AfterFlexFailure`); only a confirmed 429 rejection spends the Standard reserve | not involved |
| Budget read, then spent by a concurrent request (proactivity envelope, output cap) | two requests both see room | the reservation document, written by the budget authority | the authority's transaction | this unit returns a worst-case amount; it never reads a balance. The caller must reserve that amount atomically before the provider call and settle after; the unit does not decide "there is room" | the authority's fence |
| Reservation state changes between the attempt plan and dispatch | an order moves while a request is in flight | the evidence store (Redis, not ours) | the next request | Python re-runs the guard at dispatch (`vertex_pt_policy.py:124-141`); Go exposes the same guard as its own rule so the adapter calls it at both points with the then-current states | not involved |
| Rate card changes at a date boundary during a request | attempts either side of midnight UTC | the ledger event carries `rate_card_id` | — | each attempt is priced with the `at` its caller passes; re-pricing a stored event uses its stored id, never today's card | not involved |
| Account deletion during any decision | — | — | — | — | The unit sees no tenant data and writes none. The owner id reaches it only as an input to the cache-key hash. The caller's fence (docstore, queue guard) is unaffected |

Custody: the unit never treats a missing record as proof of anything, because it reads no
records. The two places where absence is an input are explicit: reservation state `unknown`
keeps the old order dedicated (it is not read as inactive), and usage that was not reported is
`unpriced`, never zero.

## Departures from Python

Each: Python does X; Go does Y; why; the vector or test that asserts Y. Ids are local to this
unit (`GP-n`).

- **GP-1 one compiled document.** Python parses YAML and generates lanes in process, in three
  lazily filled caches (`config_loader.py:58`, `cache_policy.py:23`, `accounting.py:1017`). Go
  loads one JSON document produced by `export_config.py` and refuses to start on any invalid or
  unknown value. Healthier: one validated artifact with one digest, no YAML parser and no
  generator in the serving path, and a configuration error fails the deploy instead of the
  first request that touches it. Asserted by `TestLoadRefusesUnknownField`,
  `TestLoadRefusesUnknownClosedValue`, `TestLoadRefusesUnknownSchema` and
  `TestLoadRefusesTrailingData`. The document is itself Python's output
  (`export_config.py --check` fails when it is stale), and `TestCompiledConfigLoads` pins what
  the Go loader makes of it.
- **GP-2 route-versus-lane mismatch is a start-up error only.** Python re-checks on every
  request and can answer `invalid_route_config` at request time (`resolver.py:80-81`, `185-194`,
  rows R6 and R7). Go checks at load; a loaded snapshot cannot produce R6 or R7, so the resolver
  has no such branch. Asserted by `TestLoadRefusesRouteLaneMismatch` and by the resolver vectors
  (no vector over the real configuration yields `invalid_route_config`).
- **GP-3 failure classes are a closed type.** Python accepts a string and raises
  `invalid_route_config` for an unknown one at decision time (`resolver.py:197-203`). Go parses
  a failure class at the boundary (`ParseFailureClass`) and every rule switches exhaustively.
  Asserted by `TestParseFailureClassRefusesUnknown`, `TestFailureClassesListsEveryConstant`.
- **GP-4 lane traits are data.** Python tests lane ids against literals in five modules (see
  Implicit state). Go reads traits from the document. Healthier: adding a Dream-like lane is a
  configuration change that the loader validates, not five code edits. Asserted by every vector
  file (the outcomes are Python's) and `TestCompiledConfigLoads`.
- **GP-5 switches are parsed once and refuse nonsense.** Python ignores an unparsable
  `LLM_GATEWAY_FLEX_FIRST_TIMEOUT_MS` (`executor.py:549-554`) and accepts any lane name in
  `LLM_GATEWAY_FLEX_FIRST_LANES` (`executor.py:543`). It reads any word outside a short list as
  "on" for two switches and as "off" for two others (`cache_policy.py:89`, `executor.py:595`,
  `600`, `dream_lanes.py:95`). It reads a malformed `OMI_VERTEX_RESERVATION_STATES` as "every
  order unknown" (`vertex_reservation_state.py:569-583`), and with an `OMI_VERTEX_PT_MODEL` that
  names no reserved order it answers `invalid_config` to every desktop Gemini request
  (`vertex_pt_routing.py:692-693`). Go returns an error at start-up for each, so a typing
  mistake stops the roll-out while the previous revision keeps serving. A flex-first timeout
  must be a positive whole number: Python turns zero or a negative number into a 1 ms cap.
  Asserted by `TestParseSwitchesRefusesNonsense`; the accepted values are covered by
  `TestParseSwitches` and the `flex`, `pt_states` and `pt_plan` vectors. The reserved-capacity
  rules themselves still answer for a pin outside the reserved orders exactly as Python does
  (`pt_action`, `pt_plan` vectors), so a caller that builds switches by hand gets Python's
  outcome.
- **GP-6 rates must be present.** Python turns a missing or non-integer rate into 0
  (`accounting.py:1032-1034`, `1136-1143`). Go refuses the document. Asserted by
  `TestLoadRefusesMissingRate`.
- **GP-7 bounded integers.** Python integers are unbounded. Go refuses a rate above 2^28
  micro-USD per million at load and prices a usage field above 2^32 tokens (2^40 token-seconds)
  as `unpriced` with basis `usage_out_of_range`, never as zero and never by overflowing. A
  reported count is held at 2^60 when it is normalised, and an integer literal of more than 18
  digits is not a complete count. Asserted by `TestEstimateRefusesOutOfRangeUsage` and
  `TestUsageNormalisationBoundsHugeCounts`. No request can reach these bounds today.
- **GP-8 fallback after output is impossible by construction.** Python gets this from the shape
  of the streaming loop (`routers/openai_compatible.py:626-665`). Go makes the phase an
  argument and switches on it. Asserted by `TestNoFallbackAfterOutput` (every failure class).
- **GP-9 a capped stream reports its own failure.** On the streaming path Python moves to the
  route's next provider after an eligible failure even when the request has a provider-attempt
  cap, and the next iteration then answers `invalid_request` "provider attempt budget
  exhausted" in place of the provider's failure (`routers/openai_compatible.py:611-612`,
  `659-662`). The non-streaming path returns the failure itself (`executor.py:766-772`). Go has
  one rule for both: a capped request stops with the failure that happened. Healthier: the
  caller sees why the attempt failed and can tell a provider outage from its own bad request.
  Asserted by `TestCappedStreamReportsItsOwnFailure`.

Not a departure: cost arithmetic. Python is already integer micro-USD. The vectors compare
cost, savings, status, card id and basis exactly, including float token counts in provider
usage (truncated in both).

## Subtract: Python not ported

| Python | Evidence | Disposition |
| --- | --- | --- |
| `is_fallback_eligible_by_default` (`credentials.py:122-131`) | no importer outside `credentials.py` and tests (`git grep` at the commit) | not ported; the lists it reads stay as data because `can_try_next_provider` and the loader read them |
| `objective` weights, `feature_bundles`, `evidence`, `promotion_gates` | no reader outside `config_loader.py` and `schemas.py` | validated by the exporter (Python), not carried into Go |
| Shared-Gemini overflow ladders and fallback chains (`vertex_pt_routing.py:329-434`, `622-639`) | imported only by `routers/desktop_proxy.py` (the BYOK boundary) | belongs to the desktop-proxy unit |
| Proactivity v2 envelope (`proactivity_budget.py:87-153`) | `config/proactivity_v2_producers.json` is `[]`, so `producer_for` denies every attempt before the envelope is built | the worst-case arithmetic is ported and vector-tested against a synthetic producer row; the request-shape checks and the fingerprint are not (see ORACLE.md) |
| Canary sampling | no route is `canary` at this commit | ported anyway: the next promotion of `chat-structured` would use it, and the bucket decides which model is paid for |
| Vertex endpoint, location and overflow-enable helpers (`vertex_pt_policy.py:254-292`) | they build URLs | gp-11 |
| Chat-agent personality, provider-request shaping, Luna sanitizer (`executor.py:1001-1234`) | request translation, not policy | gp-11 |

## Decision

**Shape A (chosen): compiled document, immutable snapshot, pure rules over values.**

```
backend/testing/go_port_vectors/gateway_policy/
    export_config.py     # runs the real Python loader; writes policy.json; --check for staleness
    generate_vectors.py  # calls the real llm_gateway.gateway functions; writes testdata/vectors
    holdout.py           # seeded sample chosen before the Go rules were written
backend-go/internal/gatewaypolicy/
    policy.json          # the compiled document (embedded; also what the vectors were made from)
    load.go wire.go      # strict decode (unknown field = error), validation, Snapshot
    switches.go          # ParseSwitches(config, lookup) (rules.Switches, error)
    hash.go              # SHA256Hex (the digest the rules take), DecodeBody, QuestionOrder
    policy.go            # the port gp-11 calls: methods on *Snapshot that gather facts and call rules
    testdata/vectors/*.json
    rules/
        types.go dyn.go  # closed sets; how a decoded JSON value is read the way Python reads it
        config.go        # Lane, Route, RateCard, CachePolicies, PTPolicy
        config_validate.go
        resolve.go fallback.go validate.go validate_shapes.go budget.go flex.go
        cost.go usage.go cache.go pyjson.go ptpolicy.go
```

- The closed sets and value types live in `rules`, not in the root, because `tools/archcheck`
  allows a `rules` package to import nothing from the module. The root imports `rules`. The
  brief's "root holds the domain types" is honoured in spirit: the root adds only the snapshot,
  the loader and the two things `rules` may not do (hashing, embedding the document).
- As built, two things moved from this sketch. The `json.dumps`-compatible encoder is
  `rules/pyjson.go`, not a root file: the cacheable-prefix estimate is a rule and needs it, and
  it uses only the standard library. A rule that hashes takes a `Digest` function and the root
  passes SHA-256. The vectors sit under the root package's `testdata/`, because the tests that
  read them need the loader and `rules` tests may not import it.
- No JSON tags on domain types. `wire.go` holds the unexported tagged structs for the document;
  the vector tests hold theirs.
- Dynamic request bodies (the validators, usage normalisers, cache boundary) are
  `map[string]any` decoded with `json.Number`, so an integer literal and a float literal stay
  distinguishable exactly as in Python.
- No ports, no context, no clock. A rule that needs "now" takes a `time.Time`; a rule that needs
  randomness takes the drawn value.
- A rejection is a value: `rules.Rejection{Code, FailureClass, Param, Message}` mirroring
  `GatewayError` (`errors.py:66-106`). gp-11 maps it to HTTP.

**Shape B (rejected): mirror the Python modules.** Parse the six YAML files in Go at start-up,
keep lane-id constants in Go code, regenerate lanes in Go from a Go copy of `model_config`.
Rejected because it needs a YAML dependency in the serving path (captain's call, and
unnecessary), duplicates `utils/llm/model_config.py` (the feature-to-model table Python still
owns) so the two runtimes would drift silently, and keeps lane behaviour implicit in ids. Shape A has one owner for the configuration (Python, until Python is retired) and one
artifact both runtimes can be compared on.

No YAML parser is needed, so no request is filed for one.

ETA: 7 hours for rules, loader, exporter, vectors and the mutation run.
