# ORACLE: gateway-policy

Kind: **vector parity** (the unit is pure rules with no route, so it has no `parity-case/v1`
corpus). Python at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551`.

## What is compared

`backend/testing/go_port_vectors/gateway_policy/generate_vectors.py` imports the serving
functions of `llm_gateway.gateway` (and `utils.llm.vertex_pt_routing`,
`utils.llm.vertex_reservation_state`, `config.vertex_reservations`), calls them on generated
inputs and writes the inputs and Python's outputs to
`backend-go/internal/gatewaypolicy/testdata/vectors/<rule>.json`. It reads no network and
refuses to run with GCP credentials in the environment. Each file names the Python functions
it called (`python`). Expected values are never typed by hand.

The Go tests in `internal/gatewaypolicy` (`Test…Vectors`, `TestHoldout`) feed each input to the
Go rule and compare the **whole** output as canonical JSON. For a refused request that is the
error code, failure class, parameter and message.

```
cd backend
env | grep -i -E 'GOOGLE_APPLICATION|CLOUDSDK|GCLOUD'      # must print nothing
.venv/bin/python testing/go_port_vectors/gateway_policy/export_config.py --check
.venv/bin/python testing/go_port_vectors/gateway_policy/generate_vectors.py --check
cd ../backend-go
go test -race -count=1 ./internal/gatewaypolicy/...
```

| File | Vectors | What varies |
| --- | ---: | --- |
| `fallback` | 1,235 | every real and synthetic route x every failure class x every provider position |
| `lkg` | 1,222 | every lane's route pair and synthetic pairs x every failure class |
| `resolve_chat` | 1,114 | every lane x request features x the Dream on-demand switch |
| `resolve_other` | 147 | embeddings and decision-model resolution for every lane, and validation order |
| `canary_bucket` | 24 | message shapes (unicode, control characters, floats, key order) x canary routes |
| `serving` | 121 | every rollout stage, real and synthetic |
| `dream_gate` | 7 | Dream routes that break the capacity pin one way each |
| `credentials` | 52 | credential mode x source x route; failure class to rejection |
| `validate_chat` | 80 | one case per validation rule and its neighbour |
| `validate_embedding` | 18 | the same for embeddings |
| `validate_systemone` | 38 | the same for decision-model requests |
| `output_budget` | 68 | caller limit shapes x route budgets; bucket edges |
| `backoff` | 600 | attempt x Retry-After x remaining budget x jitter |
| `flex` | 693 | every lane x switch settings x request shapes; timeout edges |
| `cost` | 525 | every rate card x boundary token counts x the dates its cards start |
| `rate_card` | 207 | card on a date, card by id, tier at the threshold, rounding |
| `usage` | 140 | OpenAI, Vertex and Anthropic usage payloads, well formed and not |
| `cache_policy` | 370 | every lane x every provider |
| `cache_plan` | 104 | request shapes x lane and model targets, at the 1,024-token edge |
| `cache_request` | 39 | owner scoping; whether a request asked for a cache read |
| `proactivity_envelope` | 6 | worst-case reservation (synthetic producer row; the registry is empty) |
| `pt_states` | 81 | pins and overrides x both orders' observed states |
| `pt_action` | 756 | every anchor x states x product lanes x pin |
| `pt_plan` | 792 | the attempt plan from observed states and switches, with Dream |
| `pt_guard` | 288 | dispatch guard and retiring-stream hold |
| `pt_failure` | 528 | status x message x capacity x Dream |
| `holdout` | 600 | see below |
| **Total** | **9,855** | |

Money: Python's cost arithmetic is integer micro-USD throughout, so there is no float to
differ. `cost`, `rate_card`, `proactivity_envelope` and the 220 held-out cost cases compare
cost, cache savings, status, card id and basis exactly. Zero differences.

## The hold-out

The brief asks for one file generated from inputs chosen before reading the resolver body.
That cannot be claimed here: the resolver, executor and accounting bodies are on this
lane's read-first list and were read to write the DESIGN note. What is held out instead is
the **cases**:

- `holdout.py` draws 600 cases with seed `20261210`: 60 routes built by randomly editing real
  ones (providers, fallbacks, rollout stage and percent, both fallback lists, the reserved
  flag), 260 fallback decisions on them, 120 serving selections with random messages, and 220
  cost estimates with random usage, dates, payers and traffic types.
- It was committed with the other generators in `812ad06aca8`, before any Go rule existed
  (`f71ee1dde9c` is the first Go commit). Its contents were not opened while the rules were
  written.
- First run of `TestHoldout` against the finished rules: 600 of 600 equal. No rule was changed
  after seeing a hold-out result.

For the record, the first complete run of every other file was also equal, with one
exception that was a test mistake, not a rule: `dream_gate` first compared Python's whole
pre-dispatch path with the Go capacity gate alone; it now compares with `Snapshot.Serve`.

## Mutation run (by hand, 2026-12-10)

Six one-line changes to `rules/fallback.go`, each in a scratch copy outside the worktree and
compiled in with `go test -count=1 -overlay <overlay.json> ./internal/gatewaypolicy/...`. The
worktree was not modified.

| Mutant | Vectors that went red | Killed by |
| --- | --- | --- |
| A provider-rejected request may cross routes (`provider_invalid_request` removed from the never-cross set) | `fallback` 13, `lkg` 7, `holdout` 11 | vectors |
| The last-known-good route is offered when it is the same artifact | `lkg` 194, `holdout` 3 | vectors |
| Dream may fall back (Dream check removed from `LKGEligible`) | `fallback` 5, `lkg` 5 | vectors |
| `provider_402_omi_paid` is retryable | `fallback` 95 | vectors |
| `never_fallback_on` is ignored | none | `TestNeverListWinsOverFallbackList` |
| The Luna exception applies whichever provider failed | none | `TestLunaExceptionNeedsEveryCondition` |

The two survivors are not reachable through Python either. The schema and the loader refuse a
class in both lists, so no route can show which list wins; and the exception requires the
failed provider to be Gemini while the only fallback is Luna, so "failed is the primary" adds
nothing for a route's own providers. Both conditions are in Python and are kept; the two unit
tests were added after this run and each fails on its mutant (re-run with the same overlays).

## Not compared with Python

Covered only by hand-written Go tests, because Python has no function with the same shape:

- `NextStep`, `MaxAttempts`, `AttemptCap`, `ActualFallback`: the control flow of
  `executor.execute_chat_completion`, `_execute_route` and
  `routers/openai_compatible._prepared_streaming_iterator`, restated as one decision. The
  pieces it calls (`LKGEligible`, `SelectLKG`, `CanTryNextProvider`, `Retryable`) are
  vector-compared.
- `PlanBudget`: the budget arithmetic at the top of `execute_chat_completion`.
- `AfterFlexFailure`, `FlexWindowAllows`: the branch of `_attempt_provider` that follows a
  failed Flex attempt (`executor.py:916-959`). It decides whether a second, paid Standard call
  is made, so it is ported and table-tested, but it is inline in an async loop and has no
  vector.
- `ObserveAttempt`, `RejectsOnDemand`: state updates and traffic checks inside the Vertex
  adapter mixin.
- `ValidateConfig`, `Load`, `ParseSwitches`: Go refuses more than Python does (GP-1, GP-2,
  GP-5, GP-6), so Python is not the oracle for the refusals. The values Python accepts are
  what the vectors run on.

Not ported, so not compared:

- The attempt loop itself inside `_attempt_provider` (`executor.py:781-1000`): counting
  attempts, sleeping, recording the trace and the Flex metrics. Admission, timeouts, the time
  split and the decision after a Flex failure are ported; the loop is the executor's (gp-11).
- Proactivity request-shape checks, the attempt fingerprint and the reservation itself
  (`proactivity_budget.py`). The producer registry is empty, so no attempt reaches them.
- Provider-request shaping, endpoint and URL selection, the Luna sanitizer (gp-11).

## Known differences at the edges

None changes a decision on a well-formed request.

- Text matching of Vertex error messages uses `strings.ToLower`; Python uses `casefold`. They
  differ only for non-ASCII characters that fold to ASCII letters.
- `EncodeJSON` reproduces `json.dumps` for everything `DecodeBody` yields. A lone surrogate
  escape in a request string becomes U+FFFD in Go's decoder and stays a surrogate in Python,
  so such a request hashes to a different canary bucket and cache key.
- Python's `json.loads` accepts `NaN` and `Infinity`; `DecodeBody` refuses them.
- An integer literal of more than 18 digits is a valid count in Python. Go holds the count at
  2^60, reports the usage as not complete and prices it as `usage_out_of_range` (GP-7).

## What each claim rests on

- **Compiled:** `go build ./...`, `go vet ./internal/gatewaypolicy/...`.
- **Unit-tested:** the hand-written tests in both packages.
- **Oracle-compared:** the 27 vector files above, 9,855 cases, 0 differences.
- Nothing here is integration-tested or live. No handler calls these rules yet.

## Known expected diff: SCA-2670 removed `open_loop_daily_fallback`

The product PR for SCA-2670 (2026-12-12) deletes the `open_loop_daily_fallback` feature
from `backend/utils/llm/model_config.py` and its gateway route override. Until the
`gateway-policy` port task regenerates `policy.json` and the vector files,
`export_config.py --check` and `generate_vectors.py --check` report that one lane and its
route as stale, and `request_vectors.py` / `cache_pt_vectors.py` still name the lane. That
diff is expected and must come in with the port task's regeneration, not as a hand edit to
generated artifacts in the product PR; the staged Go gateway serves nothing.
