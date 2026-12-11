# entitlements: billing reads, BYOK enrolment, budget choice, and the plan port

DESIGN: One Go resolver of the valid plan, read-only and fenced. It serves the `phonecalls.Entitlements` port and the billing GETs that need no payment-provider call. Slice 1 has no Stripe or Play I/O and no writes. `GET /v1/users/me/subscription` and every write in this unit stay on Python until their own slice.

Python reference: `origin/main` `a09850cd62db753029556299a53e7c46a9582b2a`, which contains #28056 (`5ad6a890fb9`). Integration base: Round 10 `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. The Slice 1 reader files match the reference by Git diff. Round 10 predates the #28056 webhook writer, so the plan tests seed the resulting rows. Citations without a directory are under `backend/`.

SECURITY-FINDING: count=0

## Route and port inventory

The 12 routes are the billing rows that `docs/ports/users/DESIGN.md` hands to "payments". Auth abbreviations: `uid` = `get_current_user_uid` (`utils/other/endpoints.py:312`), which applies the account fences and rejects BYOK headers that don't match the enrolment with 403, through the middleware at `utils/byok.py:191-215`. `uid-nb` = `get_current_user_uid_no_byok_validation` (`endpoints.py:412`), which applies the same deletion, cutover and plane fences (`endpoints.py:441-443`). Its path is in `_BYOK_RECOVERY_PATHS` (`utils/byok.py:112-120`), so the middleware turns mismatched keys into an empty validated set instead of a 403.

| # | Method | Path | Python | Auth | Slice |
| --- | --- | --- | --- | --- | --- |
| R1 | GET | `/v1/users/me/paywall` | `routers/users.py:1947` | uid | 1 |
| R2 | GET | `/v1/users/me/trial` | `routers/users.py:1957` → `utils/subscription.py:214` | uid | 1 |
| R3 | GET | `/v1/users/me/llm-usage` | `routers/users.py:2690` | uid | 1 |
| R4 | GET | `/v1/users/me/llm-usage/top-features` | `routers/users.py:2710` | uid | 1 |
| R5 | GET | `/v1/users/me/llm-usage/total` | `routers/users.py:3054` | uid | 1 |
| R6 | GET | `/v1/users/me/usage` | `routers/users.py:1290` | uid | 1 |
| R7 | GET | `/v1/users/me/usage-quota` | `routers/users.py:1877` | uid | 2 |
| R8 | GET | `/v1/users/budget-choice` | `routers/budget_choice.py:58` | uid-nb + rate limit `users:budget_choice` 6/60 s, fail closed (`budget_choice.py:44`, `utils/rate_limit_config.py:107`) + capability header + cohort | 2 |
| R9 | PUT | `/v1/users/budget-choice` | `routers/budget_choice.py:85` | as R8 | 2 |
| R10 | POST | `/v1/users/me/byok-active` | `routers/users.py:1324` | uid-nb | 3 |
| R11 | DELETE | `/v1/users/me/byok-active` | `routers/users.py:1350` | uid-nb | 3 |
| R12 | GET | `/v1/users/me/subscription` | `routers/users.py:1399` | uid-nb | 4 (stays on Python; see Subtract list) |
| P1 | port | `phonecalls.Entitlements.Plan(ctx, call) (rules.Plan, error)` | `internal/api/phonecalls/ports.go:76-80`; Python `utils/phone_calls.py:145-160`, `database/phone_call_config.py:91-103` | n/a | 1 |

Every route accepts `AuthFirebaseUser`. Per `docs/ports/README.md`, none takes traffic until G1–G3 are ported behind the shell's `Fence` or shown to be off. G3 (BYOK enrolment validation) is a hard prerequisite for R7, R8 and R12, whose answers depend on validated BYOK keys. R1–R6 and P1 do not read BYOK keys, but G3's 403 is part of their wire behavior.

## Python behaviour being replaced

**R1 paywall.** Constant `{"paywalled": false}`. The query and header parameters are accepted and ignored. 0 reads.

**R2 trial.** Constant `TrialMetadata`: `trial_expired=false`, `trial_duration_seconds=259200` (`subscription.py:184`), `trial_features=TRIAL_FEATURES` (`subscription.py:840`), `plan_after_trial=get_plan_display_name(basic)` (`subscription.py:849`). 0 reads. The display name comes from the catalog.

**R3 llm-usage.** `days` is an int in [1, 365] (otherwise FastAPI answers 422). `get_usage_summary` (`database/llm_usage.py:497-532`) streams `users/{uid}/llm_usage` with the filter `__name__ >= users/{uid}/llm_usage/{YYYY-MM-DD of now-days, UTC}`. This is a lexicographic key comparison, so a document whose id isn't a date but sorts after the cutoff is also aggregated. It then calls `get_top_features` with limit 5 (`llm_usage.py:553-566`), which streams the same range again. The two read sets can differ by a write that lands between them.

**R4 top-features.** One `get_usage_summary` stream, sorted by `input+output` descending and cut to `limit` in [1, 10], default 3. Ties keep Python dict insertion order, which is Firestore key order.

**R5 total.** `get_total_llm_cost` (`llm_usage.py:861-874`) streams the **whole** `llm_usage` subcollection with no bound, sums `desktop_chat.cost_usd` (`or 0.0`) and rounds to 6 decimals.

**R6 usage.** `period` ∈ {`today`, `monthly`, `yearly`, `all_time`}, default `today`. The zone is the query `time_zone` if pytz knows it, else the stored `notification_db.get_user_time_zone` (one user read) if valid, else `UTC` (`users.py:1297-1307`). `get_current_user_usage` (`database/user_usage.py:983-1036`) runs period-specific `hourly_usage` queries. `all_time` scans the full history once (`user_usage.py:942`).

**R7 usage-quota.** Uses the customer Firestore client (`users.py:1887`). Order:
1. `ladder_v1.budget_snapshot` is read.
2. If it is None, BYOK is active, and the request carries a validated `anthropic` key (`DESKTOP_CHAT_BYOK_PROVIDER`, `subscription.py:188`), return the constant `Free (BYOK)` quota (`users.py:1893-1909`).
3. Otherwise `get_chat_quota_snapshot(provision=False, required_llm_provider='anthropic')` (`subscription.py:853-906`) returns the valid subscription, plan limits, monthly chat usage and the shared-budget overlay.

**R8 budget-choice GET.**
1. Capability header `X-Omi-Held-Content` is checked, otherwise 404 `held_content_unavailable`. The cohort is checked next, with the same 404.
2. `period = UTC YYYY-MM` (`config/held_content.py:10`).
3. `resolve_transcription_allowance(uid, X-App-Platform)` runs with provisioning **on** (`subscription.py:1590-1686`).
4. `users/{uid}/budget_choice/current` is read and accepted only for this period (`database/budget_choice.py:19-21`).
5. `state = capture_state(...)` (`held_content.py:25-31`) and `ask = exhausted ∧ no choice`.

**R9 budget-choice PUT.**
1. The body has `extra=forbid`, `choice` ∈ {`on_device`, `upgrade`} and a strict-bool `dont_ask_again`.
2. A period mismatch answers 409 `budget_period_changed`.
3. An allowance that isn't exhausted answers 409 `budget_not_exhausted`.
4. A transaction (`budget_choice.py:24-40`) rejects a stored later period, or a period that rolled over during the transaction (409 `budget_period_changed`). A different existing choice for the period answers 409 `choice_already_recorded`, and the same one replays idempotently.

A choice never grants managed STT (`held_content.py:1`).

**R10 byok-active POST.**
1. Fingerprints are a map from provider (from {openai, anthropic, gemini, openrouter, deepgram}) to 64-char lowercase hex. At least one non-deepgram provider is required, otherwise 400 (`users.py:1332-1345`).
2. Each value is peppered by an HMAC with a server secret, or stored as-is when the pepper is unset (`utils/byok.py:38-60`).
3. A transaction sets `byok.active=true`, the fingerprints and `last_seen_at=now`, and deletes providers that are no longer sent (`database/users.py:414-439`). It runs under the `subscription_cache` writer fence (`users.py:442`).
4. The process-local 30 s BYOK cache is invalidated (`utils/byok.py:93`).

**R11 byok-active DELETE.** A merge sets `byok={active:false, fingerprints:{}, last_seen_at:now}` under the writer fence (`database/users.py:449-460`) and invalidates the local cache.

**R12 subscription.** This route is a read orchestrator with provider calls and writes. It is listed in full under Reads/Writes so that the decision to keep it on Python is visible.

**P1 Plan.**
1. `get_user_valid_subscription(uid)` (`database/users.py:2751-2804`) runs with provisioning **on** for phone calls (`utils/phone_calls.py:147`).
2. `_phone_call_profile_for_plan` (`database/phone_call_config.py:91-98`): None → basic; a valid plan with a missing catalog entry or a missing or unrecognized `phone_calls_profile` → `free`. An invalid `PlanType` fails parsing. The stored `pro` alias resolves to `architect` while alias retirement is off.
3. The profile's catalog limits follow. The `phone_call_config/default` overlay and the month's counter belong to phone-calls, not to this unit.

## Subscription and usage truth model

### Valid plan (the one rule P1, R7, R8 and R9 share)

Python: `database/users.py:2531-2804`, `utils/subscription.py:1590-1686`. Go implements it once in `internal/api/entitlements/rules` (pure) and reads the input through one fenced Firestore read.

1. **Read** `users/{uid}` fields `subscription` and `stripe_renewal_state`, plus `referral_campaign_grant` when `OMI_REFERRAL_CAMPAIGN_ENABLED=true` (`config/referral_campaign.py:6-10`; projection list `database/fsr_read_cache.py:128-131`). The Python `subscription_cache` Redis cache and request memo (`fsr_read_cache.py:101-140,271-336`, TTL ≤ 60 s) are an optimization. Go reads Firestore every time; this is departure D2.
2. **Normalize.**
   - A missing document, or a missing `subscription` field, is the default basic subscription: `plan=basic`, `status=active` (`get_default_basic_subscription`, `subscription.py:1024`). Python **writes** that default when provisioning is on (`database/users.py:2578-2585`); Go never does (D1).
   - A stored `plan: free` reads as basic. Python writes the migration back (`database/users.py:2565-2567`); Go doesn't (D1).
   - A malformed `subscription` (not a map, or a strict parse failure) is an error, never basic (`parse_snapshot_strict`, `database/users.py:2563`).
3. **Stripe renewal projection** (`database/users.py:2013-2026`). When the plan isn't basic, free or null, the status isn't `canceled` or `incomplete_expired`, the provider isn't `play`, and `stripe_renewal_state.subscription_id == subscription.stripe_subscription_id`, then `cancel_at_period_end := stripe_renewal_state.cancel_at_period_end`. This doesn't change validity, but R7 and R12 expose it.
4. **Referral grant projection** (`utils/referral_campaign.py:137-171`). This runs only when the campaign is on. It applies only when commercial access isn't active: the plan is basic or free, or `current_period_end` is a number earlier than now. A paid plan with a non-numeric end counts as active. The grant must match campaign id, have `status=active`, integer `starts_at ≤ now < ends_at`, and no `paid_coverage` interval may contain now. The projection is then `plan=unlimited_v2, status=active, period=[starts_at, ends_at]`.
5. **Validity** (`database/users.py:2794-2804`):
   - basic and `status==active` → basic.
   - basic and any other status → **None**, meaning no valid subscription.
   - A paid plan with `current_period_end ≥ now` → that plan.
   - A paid plan with a missing, zero, or past end → default basic.
6. **Consumers.**
   - P1 maps None to basic and then to the `free` profile.
   - The allowance resolver maps None to `subscription_inactive`, which means on-device (`subscription.py:1641-1644`).
   - R7 maps None to basic (`subscription.py:868`).

### Transcription allowance (R8, R9; R12 later)

`resolve_transcription_allowance` (`subscription.py:1590-1686`) never raises. The order is:

1. reviewer → `managed, unlimited, marketplace_reviewer`
2. uid `omi-release-probe` → `release_probe`
3. BYOK active **and** a validated `deepgram` key on this request → `byok`
4. no valid subscription → `subscription_inactive`
5. ladder budget present → `usage_budget_exhausted` or `usage_budget_available`
6. catalog `transcription` allocation null → `plan_unlimited`
7. usage unreadable or untrusted → `usage_invalid` (on-device)
8. remaining > 0 → `plan_within_allowance`
9. otherwise a support credit may fund it, else `plan_allowance_exhausted`

Any exception → `allowance_unavailable` (on-device, **fail closed**). R9 accepts only `plan_allowance_exhausted` and `usage_budget_exhausted`. A transient failure is therefore a 409 `budget_not_exhausted`, never a recorded choice.

Monthly usage (`subscription.py:1497-1534`):
- `SUBSCRIPTION_LAUNCH_DATE` unset, invalid or in the future → `{}` (zero usage).
- When STT-cap dispatch is on, an unset or invalid date raises instead, which becomes `allowance_unavailable`.
- Otherwise `hourly_usage` is read from the launch date through the UTC month.

### BYOK

Active means all of the following (`database/users.py:401-413`): `byok.active` is true, `last_seen_at` is a datetime, and `now - last_seen_at ≤ 7 d`. `last_seen_at` is written only by R10 and R11, so an enrolment lapses 7 days after activation unless the client re-posts. BYOK changes entitlement only together with the **request's validated keys**:
- R12 synthetic `unlimited` + `byok` feature: an LLM key whose provider is enrolled (`subscription.py:191-205`).
- The allowance: a `deepgram` key.
- R7: an `anthropic` key.

Activation alone grants nothing on a request without keys.

### Provider truth (R12 only; nothing in Slices 1–3 reads Stripe or Play)

Stored Firestore state is the source of truth for every route in Slices 1–3. #28056 changes the **webhook writer** (`routers/payment.py:2122-2143`, `utils/late_subscription_event.py:41-92`):
- A paid-shaped event is compared with a live `Subscription.retrieve` on status and on `_paid_shape` (`items[0].price.id`, `current_period_end`, `cancel_at_period_end`, `cancel_at`).
- If live is no longer active or trialing, the event is ignored.
- If live differs on shape, the **live** object is projected and written.
- A failed, malformed or mismatched live read fails open to last-delivery-wins, which is observable through `record_fallback`.
- `BILLING_STALE_SUBSCRIPTION_EVENT_GUARD=false` turns the guard off.

The readers in this unit therefore inherit #28056 by reading what it wrote. They never re-adjudicate event order, so Go reads need no ordering logic. R12 alone calls Stripe on GET: `reconcile_basic_plan_with_stripe` (`subscription.py:1890-1978`) heals a stored row only when it is basic or a paid row whose period has passed. It never overrides a live paid row, so it cannot undo a #28056 projection.

### Fail-open and fail-closed

| Dependency failure | Python | Go (Slices 1–3) |
| --- | --- | --- |
| Firestore read of the user, subscription or usage | P1: error → phone-calls 5xx, no call. R7: 500. R8/R9: allowance `allowance_unavailable`, so GET answers `state=unavailable`, `ask=false` and PUT answers 409 | identical |
| Redis `subscription_cache` read or publish | falls back to Firestore (`fsr_read_cache.py:300-302,334-335`) | no Redis read |
| Redis rate limit `users:budget_choice` | **fail closed** (`budget_choice.py:44`) | identical; the shell limiter is configured fail-closed for this policy |
| Ladder budget read | an exception inside the allowance → `allowance_unavailable`; an exception in R7 → 500 | identical |
| Malformed subscription document | strict parse error (5xx), never basic | identical |

## Reads, writes, cost and implicit state

Reads count Firestore document reads in Python's business logic, excluding auth. Go adds the fence's deletion-marker read to every `FencedRead` (`internal/platform/docstore/fenced_read.go:15`).

| Route | Python reads | Python writes on the request | External | Go reads | Go writes |
| --- | --- | --- | --- | --- | --- |
| R1, R2 | 0 | 0 | 0 | 0 | 0 |
| R3 | 2 × D, where D = llm_usage docs ≥ cutoff (non-date ids also counted) | 0 | 0 | marker + D in one full-document scan (D3) | 0 |
| R4 | D | 0 | 0 | marker + D in one full-document scan | 0 |
| R5 | **all** llm_usage docs (unbounded) | 0 | 0 | marker + all (same set; cost noted in Open questions) | 0 |
| R6 | user time zone (0–1) + period query (today: hours of day; monthly: ≤ 31 days/744 h; all_time: full history) | 0 | 0 | marker + same | 0 |
| R7 | ladder state + user (subscription, byok; memoized) + monthly chat usage | 0 (`provision=False`) | 0 | marker + same | 0 |
| P1 | user (subscription [+grant]) | **default plan or `free` migration when absent** (`database/users.py:2565-2585`) | 0 | marker + 1 user | **0** (D1) |
| R8 | budget-choice doc + user + ladder + monthly hourly_usage + support credit | **default plan or migration** (allowance provisions; `subscription.py:1640-1642`) | 0 | marker + same | **0** (D1) |
| R9 | as R8 + transactional read of the choice doc | choice doc (1 W) + default/migration | 0 | as R8 | choice doc only, inside `docstore.Fenced` |
| R10 | transactional user read | user `byok` (1 W); Redis writer-fence BEGIN/END (2 EVAL); local cache pop | 0 | marker + user | user `byok` + writer fence (request `fsr-writer-fence`) |
| R11 | 0 | user `byok` merge (1 W); writer fence; local cache pop | 0 | marker | same |
| R12 | see the R12 list below | **see the R12 list below** | Stripe: up to 7 calls | not ported | not ported |

**R12 hidden write-on-GET and provider calls** (the reason it is Slice 4):
1. Default subscription provisioning and the `free → basic` migration on the user document (`routers/users.py:1685,1690` → `database/users.py:2565-2585`).
2. `reconcile_basic_plan_with_stripe` (`users.py:1687`, `subscription.py:1890-1978`):
   - Stripe `Subscription.retrieve` → `Subscription.list(customer, active)` → `Subscription.search(metadata.uid)`.
   - On a heal it writes `users/{uid}.subscription` and `stripe_customer_id` (`subscription.py:1884-1887`).
   - The search is gated by a Redis `SET billing:uid_heal:{uid} NX EX 86400` claim, which is itself a write (`utils/stripe_uid_heal.py:27-46`).
3. Screen-vector billed identity runs a forced Stripe `Subscription.retrieve` (`users.py:1703-1717`, `utils/screen_vector_entitlements.py:112-146`). It has a process-local cache: 60 s on success, 5 s on failure.
4. Plan prices: Redis `stripe_price:{id}` (24 h TTL), filled on a miss from Stripe `Price.retrieve` (`users.py:1598-1607`).
5. Local-currency offer lookup (`users.py:1378-1396`) and the mobile `payment_issue_for` Stripe read (`users.py:1866-1872`).
6. Play account map `remember_account_once` (Firestore write, once per process per id; `users.py:1500-1504`, `database/play_subscriptions.py:118-125`).
7. Telemetry writes in auth (`record_user_platform`, `record_client_device`; `endpoints.py:445-463`). These apply to every route and belong to the shell.

The route runs under a `ListReadBudget` (≤ 24 s; `utils/billing_reads.py:21-27`) and forces fresh `subscription_cache` reads (`users.py:1443`). Its comment at `users.py:1490` ("kick recovery") is stale: `attach_subscription_held_audio` doesn't start recovery (`utils/sync/held_audio_summary.py:120-124`).

**Implicit state.**
- The Python caches `subscription_cache` (Redis, ≤ 60 s, generation-fenced) and the BYOK in-process TTL cache (30 s, `utils/byok.py:70-73`) remain readers of state that Go writes. A Go R10 or R11 that skips the writer fence lets a Python instance serve the previous BYOK state for ≤ 60 s from Redis plus ≤ 30 s from process memory. Even with the fence, the 30 s process cache on **other** Python instances isn't invalidated. This matches Python behaviour today, since Python's own invalidation is process-local.
- `budget_period()` is the UTC calendar month. A request that crosses midnight UTC at the month boundary is caught by the transactional recheck (`database/budget_choice.py:28-31`).
- Catalog-derived values (plan display names, allocations, chat unit, `phone_calls_profile`, `TRIAL_FEATURES`) come from `config/plan_catalog.json` and environment overlays (`subscription.py:681-835`). Go reads the catalog only, never the `*_LIMIT_PER_MONTH` overlays. This matches `transcription_allowance_seconds` (`subscription.py:1562-1572`). D4 applies to R2 trial features and the R7 chat limit, where Python honours the legacy chat env overlay (`subscription.py:767-796`).

## Crash and race table

| Interleaving | Python outcome | Go outcome |
| --- | --- | --- |
| Out-of-order paid webhooks (t2 cancel toggle delivered before t1 upgrade) and a GET in between | #28056 projects live state on the late event. A GET reads whichever row is stored and is corrected by the next write. | Same. Readers never reorder. Parity case `ent-plan-28056-projected` seeds the projected row and `ent-plan-28056-stale-fail-open` the last-delivery-wins row; both must answer what the row says. |
| Webhook write lands while Python serves `subscription_cache` | The writer fence makes cached reads fall through (`fsr_read_cache.py:339-369`). The TTL caps staleness at 60 s if invalidation fails. | No cache; reads see the committed row. |
| Paid period ends, renewal webhook missed | Readers see default basic. R12 heals it from Stripe on app open. | P1, R7, R8 see basic until Python R12 or the webhook heals the row. That matches Python for these routes, which never heal. |
| Concurrent R9 with different choices | Transaction: the first commits, the second gets 409 `choice_already_recorded`. | `docstore.Fenced` transaction, same outcome. |
| R9 retried across a month rollover | 409 `budget_period_changed` inside the transaction | identical |
| R10 and R11 race | Last commit wins. Both bump the writer fence. | identical, with D5 |
| Account erasure starts after the auth fence passes | The auth fence checks the marker once (`endpoints.py:441`). A later provisioning write on P1 or R8 can recreate `users/{uid}.subscription` on an erasing account. | Reads are `FencedRead`, so a marker answers the fence's refusal. Slices 1–3 write only R9 (subcollection) and R10/R11 (`byok`), all inside `docstore.Fenced`. No resurrection. |
| Redis down | `subscription_cache` falls back to Firestore. Rate limit on R8/R9 refuses. The uid-heal claim skips the search. | No cache to lose. Rate limit refuses on R8/R9. |
| Firestore query interrupted mid-stream (R3–R6) | 5xx | 5xx; no partial sum is returned |

## Departures from Python

- **D1 No write on GET.** P1, R7, R8 and the allowance read in R9 never provision a default subscription or migrate `free`. Python returns the same in-memory default it would have written, so the response is identical; only the write disappears. Python readers keep their own provisioning until R12 moves. Oracle cases: `ent-plan-missing-subscription` and `ent-budget-choice-missing-subscription` compare the response and assert Go wrote nothing.
- **D2 No `subscription_cache` reads.** Go reads Firestore each time, so it is never staler than Python and is fresher by up to 60 s. Cost: one user read per resolve (measured in Cost). Oracle: `ent-plan-cache-stale` seeds a Redis envelope that disagrees with Firestore and expects the Firestore answer.
- **D3 One snapshot for R3.** Go derives the ranking from the same summary. R3 and R4 use Round 10's full-document transactional scan with an inclusive key bound. R6 also derives its total and history from one fenced snapshot. On equal token totals, the ranking preserves the first document that introduced each feature. Within one document, Go uses lexical feature order. The Round 10 draft fixture produced a different order in Python in eight recordings. [Ranking request](requests/same-document-ranking-ties.md)
- **D4 Catalog only for limits.** R2 and R7 use the catalog chat limit. The supplied `ro-prod` observation at `2026-12-11T06:21Z` found `FREE_CHAT_QUESTIONS_PER_MONTH` unset on `backend-p118351b-61730`. This covers R2 and the Basic chat overlay for R7 on that revision. Before routing R7, obtain the same evidence for its other applicable overlays.
- **D5 Fenced writes.** R9, R10 and R11 run in `docstore.Fenced`; Python's do not.

## Slices

1. **Slice 1:** R1–R6, plus P1 as `internal/adapters/entitlementstore.Plans`, which implements `phonecalls.Entitlements`. Package layout:
   - `internal/api/entitlements` (handlers)
   - `internal/api/entitlements/rules` (valid plan, renewal and grant projections, phone profile)
   - `internal/adapters/entitlementstore`
   - `cmd/apid/mount_entitlements.go`, `cmd/parityd/unit_entitlements.go`
   - `parity/corpus/entitlements/`

   No Stripe, Play or Redis client. No writes.
2. **Slice 2:** R7, R8, R9. This needs the allowance resolver (ladder budget, support credit, monthly usage) and the held-content capability, cohort and flag readers. Gated on D4 evidence and G3.
3. **Slice 3:** R10 and R11. These need the `fsr-writer-fence` primitive and the BYOK pepper secret (an existing-key ref, `BYOK_FINGERPRINT_PEPPER`). Gated on G3.
4. **Slice 4:** R12 stays on Python. It moves only with a Stripe read port, a decision on its writes on GET, and the Wave 4 payments unit.

## Subtract list and non-goals

- All 22 `routers/payment.py` routes (checkout, upgrade, cancel, webhooks, Connect, PayPal, portal, payment methods, app subscriptions, storefront and offers; decorators at `payment.py:605-2877`) go to Wave 4 U-24.
- `POST /v1/users/me/llm-usage` (`users.py:3036`) stays deferred until the gateway accounting decision. The gateway writes `users/{owner}/llm_usage` rollups (`docs/ports/gateway/DESIGN.md:95-100`); R3–R5 only read them.
- Not in this unit: Stripe reconciliation, the uid heal, the late-event guard, Play binding, local currency, the screen-vector capability, the free-minutes warning, the held-audio summary and the processing backlog. All of them are R12 components.
- `phone_call_config/default` overrides and the monthly call counter stay with phone-calls.

## Shared requests

- `requests/plan-catalog.md`: one shared Go plan catalog, generated from `backend/config/plan_catalog.json` with a drift test, shared by this unit and `cmd/gatewayd/config.go:124`.
- `requests/phonecalls-entitlements-wiring.md`: replace `phonecallstore.UnportedPlans` (`internal/adapters/phonecallstore/usage.go:84-92`) and the parity fixture `phoneFixturePlans` (`cmd/parityd/unit_phone-calls.go:64-90`) with `entitlementstore.Plans`. `builder` already carries `Docs` and `Clock`, so it needs no new field.
- `requests/full-document-scan.md`: a transactional key-range scan for dynamic LLM feature fields.
- `requests/fsr-writer-fence.md` (Slice 3): a Go port of the Python `subscription_cache` writer fence (`fsr_read_cache.py:339-385`), so Go writes invalidate Python's Redis reads.

## Cost

- Each fenced store transaction adds one deletion-marker read.
- D1 in the HTTP corpus allows only the metered transaction marker read. The malformed total-cost case uses this allowance because Go reads six documents and Python reads five.
- P1 and R7 lose the Python cache hit (D2). The upper bound is one user read per request, where Python's hit costs 1 Redis EVAL.

Metrics: `omi_api_requests_total` and `omi_api_request_seconds` per route, plus Firestore reads per request. Measure Firestore reads per R3 request after the shared scanner change. One full-document range pass replaces two in Python.

## Parity and mutation test plan

The corpus lives in `parity/corpus/entitlements/`. Every case seeds an explicit `users/{uid}` document. The fixed clock is mid-month UTC, except where a case says otherwise.

| Dimension | Values |
| --- | --- |
| Subscription shape | absent doc; doc without `subscription`; `plan: free`; basic active; basic `inactive`; paid future end; paid past end; paid end missing; malformed (string, bad enum) |
| #28056 | `ent-plan-28056-projected` (row = live projection after a late t1 event); `ent-plan-28056-stale-fail-open` (row = stale t1 snapshot) |
| Renewal projection | matching id; id mismatch; `provider: play`; `status: canceled` |
| Referral grant | campaign off; on with commercial active; on with lapsed basic and a valid grant; grant outside window; `paid_coverage` covering now; wrong campaign id |
| Phone profile | basic → free; plan without `phone_calls_profile` → free; valid plan missing from catalog → free; invalid enum → error; paid → paid; read error → error |
| BYOK (Slice 2/3) | active with fresh heartbeat; active with heartbeat 7 d + 1 s; inactive; validated `anthropic` vs `deepgram` vs no key; mismatched key on a recovery path vs a non-recovery path (403) |
| Quota boundaries | used = limit − 1, = limit, > limit; limit null; ladder `budget_percent` 99/100; chat unit `question` vs `usd_cent` |
| Allowance | launch date unset, future, past, invalid (dispatch on/off); usage `transcription_seconds` negative, bool, null; support credit present |
| Budget choice | no capability → 404; out of cohort → 404; period mismatch; not exhausted; idempotent replay; different choice → 409; stored later period |
| Redis down | R8/R9 limiter refuses; P1/R7 unaffected (no Redis) |
| llm-usage | days 1/30/365/0/366; non-date doc id after the cutoff; tie ordering; empty collection; `cost_usd` null |
| Usage | each period; invalid query zone with stored zone; both invalid → UTC; DST-boundary day |
| Erasure | deletion marker present → fenced refusal on every route; no document created |

Mutation checks that the corpus must kill:
- `≥` → `>` on the period end
- dropping the basic-status check
- treating None as `paid`
- dropping the grant window bounds
- reading the overlay instead of the catalog
- counting both R3 passes
- removing the R9 transactional period recheck
- R9 writing outside `Fenced`
- the heartbeat TTL off by one

## Open questions

- R5 has an unbounded subcollection scan. Go keeps it for parity. A bound or a maintained total is a product decision for after cutover; it is not made here.
- Slice 4 needs a decision on whether Go R12 may write on GET at all: reconcile, provisioning, the Play map and the uid-heal claim.
