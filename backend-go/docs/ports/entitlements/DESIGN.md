# Entitlements for D4

This branch carries gp-27 from `go-port/integration` at `4eea163ae93f` on
`lane/cloud-d4-phonecalls` at `3f85fb8c1e02`. The audit used Python at
`origin/main` commit `a4d6bca7aa414e2e053e3770e411cfd0c07fb91c`.
Paths below are relative to `backend/`.

## Allowlist candidates

All six routes accept Firebase or enabled admin impersonation and enforce the deletion gate.
Keep the shell's account, cutover, plane and BYOK checks in place before routing
traffic. This slice does not change the binary or enable traffic.

| # | Method | Path | Python | Auth | Slice |
| --- | --- | --- | --- | --- | --- |
| R1 | GET | `/v1/users/me/paywall` | `routers/users.py:1947` | uid | 1 |
| R2 | GET | `/v1/users/me/trial` | `routers/users.py:1957` → `utils/subscription.py:214` | uid | 1 |
| R3 | GET | `/v1/users/me/llm-usage` | `routers/users.py:2690` | uid | 1 |
| R4 | GET | `/v1/users/me/llm-usage/top-features` | `routers/users.py:2710` | uid | 1 |
| R5 | GET | `/v1/users/me/llm-usage/total` | `routers/users.py:3054` | uid | 1 |
| R6 | GET | `/v1/users/me/usage` | `routers/users.py:1290` | uid | 1 |

There are no mutating routes. The phonecalls plan port is an internal read.
Keep usage-quota, subscription, both budget-choice methods and both byok-active
methods on Python. Subscription and budget-choice GETs can write.

## Python behavior

**R1 paywall.** Constant `{"paywalled": false}`. The query and header parameters are accepted and ignored. 0 reads.

**R2 trial.** Constant `TrialMetadata`: `trial_expired=false`, `trial_duration_seconds=259200` (`subscription.py:184`), `trial_features=TRIAL_FEATURES` (`subscription.py:840`), `plan_after_trial=get_plan_display_name(basic)` (`subscription.py:849`). 0 reads. The display name comes from the catalog.

**R3 llm-usage.** `days` is an int in [1, 365] (otherwise FastAPI answers 422). `get_usage_summary` (`database/llm_usage.py:497-532`) streams `users/{uid}/llm_usage` with the filter `__name__ >= users/{uid}/llm_usage/{YYYY-MM-DD of now-days, UTC}`. This is a lexicographic key comparison, so a document whose id isn't a date but sorts after the cutoff is also aggregated. It then calls `get_top_features` with limit 5 (`llm_usage.py:553-566`), which streams the same range again. The two read sets can differ by a write that lands between them.

**R4 top-features.** One `get_usage_summary` stream, sorted by `input+output` descending and cut to `limit` in [1, 10], default 3. Ties keep Python dict insertion order, which is Firestore key order.

**R5 total.** `get_total_llm_cost` (`llm_usage.py:861-874`) streams the **whole** `llm_usage` subcollection with no bound, sums `desktop_chat.cost_usd` (`or 0.0`) and rounds to 6 decimals.

**R6 usage.** `period` ∈ {`today`, `monthly`, `yearly`, `all_time`}, default `today`. The zone is the query `time_zone` if pytz knows it, else the stored `notification_db.get_user_time_zone` (one user read) if valid, else `UTC` (`users.py:1297-1307`). `get_current_user_usage` (`database/user_usage.py:983-1036`) runs period-specific `hourly_usage` queries. `all_time` scans the full history once (`user_usage.py:942`).


## Phonecalls plan

`internal/adapters/entitlementstore.Plans` reads one fenced user snapshot.
It normalizes legacy free and pro aliases, applies the Stripe renewal projection,
and checks referral windows and paid coverage before evaluating validity.
Active Basic, inactive Basic and expired paid subscriptions all map to the free
phone profile. A paid period remains valid through its end even after cancellation.
Malformed subscription rows fail the lookup. Phonecalls owns configuration
overrides and usage counters. See `database/users.py` (`get_user_valid_subscription`),
`utils/referral_campaign.py`, `utils/phone_calls.py` and `database/phone_call_config.py`.

## Differences retained from integration

- Go never provisions or migrates a subscription. It reads Firestore directly,
  bypassing Python's potentially stale subscription cache.
- R3 and R6 use one fenced snapshot per response. Python can observe changes
  between reads. Tied features retain first appearance across documents.
  Ties within a document use lexical order in Go because Python's order varies.
- R2 uses the catalog default of 30 Basic chat questions. Verify that
  `FREE_CHAT_QUESTIONS_PER_MONTH` is unset or equivalent before routing.
- Zone names follow pytz 2024.1 case-insensitively. Offset rules come from
  the Go runtime's zone database and can differ across tzdata releases.

## Regression checks

`TestSliceOneRoutesOnFirestore` covers all six GETs, including Pydantic integer
separators and bounds. `TestZoneMatchesPytzNames` checks zone fallback.
`TestInvalidHour` covers invalid stored hours, which fail today's read and
are skipped for local months and years. `TestStoredPlanAndNoWrites` and
`TestFencedAndFailedPlan` check profile resolution, fencing and write absence.

## Implicit state

Python uses the request identity, validated BYOK context, current time, local
timezone database, catalog settings and subscription cache. Go receives the
authenticated call, clock and plan flags from its caller. The usage counters,
stored timezone, subscription and grant remain in Firestore.

## Crash and race table

| Event | Durable outcome |
| --- | --- |
| Cancellation or crash during a scan | No writes. A retry starts a fresh read. |
| Concurrent usage or plan update | A fenced snapshot returns one consistent version. A retry can see the update. |
| Account deletion marker visible at snapshot start | The store refuses the read. No default subscription is recreated. |
