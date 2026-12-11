# Experiments registry

Every running or planned test, ours and the Superwall agency's, in one table. A test that is not in
this table enrolls nobody.

## Shared rules

- Each test is assigned in exactly one place and keeps a control group.
- Judged in PostHog on paid subscribers and Stripe revenue per exposed account.
- Prices, paywall terms and traffic splits are Nik's call. Every arm is shown to him as a rendered
  screen, and its rule stays absent or at 0% until he says yes.
- Every new arm shows a yearly price per month first (for example "US$16.58/mo, US$199 billed
  yearly"). Nik, Dec 9 2026.
- The baseline arm reports `control` in its exposure, so PostHog compares every arm against it.

## Tests

| Test | Key | Surface | Audience | Arms | Assigned in | Exclusions | Owner | Primary; guardrails | n per arm; flow | Start; read | PostHog | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `paywall-trial-yearly-only` | onboarding trial paywall terms | onboarding population (below), iOS + Android | `control` trial on both plans / `yearly_only` | Omi flag store, server, 50/50 | not in #27899 or #27897; independent of test 3; test 5 must not offer `yearly_only` accounts the switch to monthly | tests 1/3 builder (#27917) | revenue per exposed reader, day 14; cancellations, churn, refunds | 1,500; 127/arm/day at 100% | Dec 17 if the build and Nik's yes are in; enrolment ends Dec 29; read Jan 12 | 708394 | built, PR open, no rule |
| 3 | `onboarding-trial-paywall-after-connect` | onboarding paywall placement | onboarding population, iOS + Android | `control` at sign-up / `after_connect` / `both` | Omi flag store, server, thirds | not in #27899; independent of test 1 | tests 1/3 builder (#27917) | revenue per enrolled account, day 21 (exposure at enrolment, an arm moves the paywall); trial starts | 2,100; 85/arm/day at 100% | Dec 17 if ready; enrolment ends Jan 11; read Feb 1 | 708395 | built, PR open, no rule |
| 4 | `yearly-switch-price-test` | monthly to yearly switch offer (Home, Settings, Plans & Billing) | eligible Stripe monthly payers: 1,097 today, plus new ones | `control` today's offer / `first_year_199` / `holdout` no offer | Omi flag store, server, thirds | owns `mobile-yearly-switch-prompt` while it runs; report test 5 by test 4 arm | test 4 builder (#27909) | revenue per exposed payer, day 60 and 90; switch rate day 30; churn, refunds | about 366 at once | Dec 17 if ready; switch read Jan 16; revenue read Feb 15 and Mar 17 | 708396 | built, PR open, no rule |
| 5 | `cancel-offer` (proposed) | cancel flow, set C: "too expensive" gets the first year at US$199 shown per month, other reasons get free time | trial and paid-yearly cancellers (paid monthly keep today's 50% for 3 months) | `control` today's screen / `offer`, half of each group | Omi flag store, server, 50/50 per group | independent of test 4 | cancel-flow builder | revenue per exposed account, day 30; plans kept, refunds | 780; about 18/arm/day | about Dec 22 (being built); enrolment ends about Feb 2; read about Mar 4 | 708397 | building |
| #27897 | `paywall-decline-offer` | sheet after a reader leaves the yearly trial checkout | free, trial-eligible, USD, Stripe build | `control` monthly 7-day trial / `long_trial` yearly 30-day trial / `first_year_199` | Omi flag store, server, thirds | not in #27899; starts only after test 1 reads, because test 1's `yearly_only` removes its control | Goal: Conversion | revenue per exposed account, day 45; trial starts, churn | 300; about 17/arm/day | not started, needs Nik's yes; not before Jan 12 | 708246 | built, PR open, no rule |
| #27899 | `superwall-paywalls` | every free-reader paywall (after sign-up, chat quota, held audio, usage page and the other openers), drawn by Superwall | the rule's share of accounts on its platforms, size Nik's call; only free, trial-eligible Stripe buyers reading English see a Superwall paywall | the enrolled share gets Superwall / the rest keeps today's paywalls (the control) | Omi flag store rule, same hash on phone and server; no split inside the app | its accounts leave tests 1, 3 and #27897 | Goal: Conversion | revenue per exposed account, day 14; trial starts, Superwall fallback | 780; at 50% of iOS about 78/day on the Superwall side from onboarding, other openers not counted | not started, needs Nik's yes | none (draft 708247 is obsolete) | built, no rule |
| agency | inside the `superwall-paywalls` share | Superwall paywall screens | accounts `superwall-paywalls` enrolls | challenger screens vs the current Superwall screen, set up in the Superwall dashboard | Superwall campaigns 124046 (`omi_onboarding_paywall`), 124075 (`omi_paywall`), 124047 (`omi_checkout_abandoned`) | never a second arm of #27899; prices and trial terms stay today's | Superwall agency | trial starts and purchases in Superwall | 780; flow is the enrolled share | after #27899 starts | none (read in Superwall) | slot reserved |

Tests 1 and 3 are split independently, so one account can be in both. They take everyone in the
onboarding population from day one, because #27899 and #27897 have no start date. If #27899 starts at
50% of iOS, tests 1 and 3 lose about 78 accounts a day (30%) and their dates move about 40% later.

Dates assume the store builds carrying #27917 and #27909 are live on Dec 17. Christmas brings more new
owners, so reads may come earlier.

## Ended tests

| Test | Key | Surface | Ended | Decided by | Outcome | Record |
|---|---|---|---|---|---|---|
| EXP-001 | `DAY3_REENGAGEMENT_EMAIL_ENABLED` (experiment id `EXP-001-day3-reengagement`) | macOS day-3 re-engagement email, backend job `day3-reengagement-email-job` | 2026-12-10 | David | Killed without a confirmatory readout: interim negative, endpoint ambiguous, readout 43 days overdue. Inconclusive-negative. Prod kill switch `DAY3_REENGAGEMENT_EMAIL_KILL_SWITCH` is on, so the job enrolls and sends nobody | `backend/docs/experiments/EXP-001-day3-reengagement.md` |

## Where the numbers come from

- Onboarding population: new accounts whose first `Paywall Opened` with `source = onboarding` fell
  in Nov 26-Dec 9 2026 and that had no `Billing Subscription Started` before it. That is 255 a day
  (iOS 157, Android 97, iPad 2). Every Android build buys through Stripe (`ANDROID_BILLING=stripe`),
  so all of Android counts. Counting only device owners (iOS 77, Android 34) would stretch every read
  about 2.3 times.
- Pitfall: in HogQL a left join returns 1970-01-01 for a missing row, not null. A
  `bt is null or bt >= first_open` test therefore counts every never-billed account as billed. That
  is how one draft got about 80 a day.
- Per-arm targets: test 1, 1,500 for revenue per viewer (780 detects a 7-point change in trial
  starts); test 3, 2,100 for paid subscribers per entrant, because only the order changes; #27897,
  300 to 350; test 5, 780 detects a 7-point change in plans kept.
- Test 4: Stripe live, Dec 9: 1,341 on the monthly price, 1,097 can switch today.
- Test 5: Stripe cancel requests, Nov 26-Dec 9, all channels: yearly trial 288, monthly trial 142,
  paid yearly 89 in 14 days, so about 37 a day.

## PostHog experiment per test

Assignment stays where the table says. PostHog holds only the results view:

- The PostHog experiment uses the **same key** as the test, so the shipped exposure,
  `$feature_flag_called` with `$feature_flag = <key>` and `$feature_flag_response = <arm>`
  (`AnalyticsManager.recordFeatureFlagExposure`), counts with no client change.
- Its flag row stays **inactive or at 0%** and nothing evaluates it: current clients read flags from
  the Omi store, and old builds that still call PostHog `/flags` never ask for these keys.
- The registry row says `posthog: {row: expected, role: readout}` (rule 2 in
  `backend/docs/feature-flag-registry.md`). `backend/scripts/omi_flags.py` writes such experiments and
  refuses `--mirror-posthog` for them; `scripts/posthog_flag_sync.py` lists a readout row that could
  serve.
- Launching the experiment in PostHog only starts the results clock. Enrolment is the store rule.

All six drafts (708394-708397, 708246, 708247) use Stripe revenue per exposed account as the primary
metric: the synced `stripestripe_invoice` table joined to the person by email (`amount_paid`, cents).
Secondary metrics and guardrails are PostHog events.

## Sampling

PostHog keeps a 2% sample of any event that is not exempt (`contracts/analytics/posthog.json`,
keep-list function). An experiment's exposure and outcome events must be kept in full:

- `$feature_flag_called` and every other `$` event pass.
- Names containing onboard, paywall, subscri, purchase, checkout, trial, plan, pricing, upgrade,
  signup, sign up, sign in, login or experiment pass.
- Anything else must be listed in the keep-list `events` with a reader, an estimate and
  `purpose: product`. `Retention Offer Shown` and `Retention Offer Accepted` are listed for the cancel
  flow.

Check a new event before enrolment:
`python3 -c "import sys,json; sys.path.insert(0,'scripts'); import check_posthog_config as c; print(c.effective(json.load(open('contracts/analytics/posthog.json')), '<Event Name>')[0])"`
must print 100.0.
