# Experiments registry

Every running or planned test, ours and the Superwall agency's, in one table. Each test is assigned in
exactly one place, keeps a control group, and is judged in PostHog on paid subscribers and revenue
per exposed account. A test that is not in this table does not enroll anyone. Prices, paywall terms
and traffic splits are Nik's call: every arm is shown to him as a rendered screen before its rule
leaves 0%.

## Tests

| # | Key | Surface | Platform | Audience | Arms | Assigned in | Mutual exclusions | Owner | Primary metric; guardrails | n per arm (flow/day) | Start; read | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| #27897 | `paywall-decline-offer` | sheet after a reader leaves the yearly trial checkout | iOS, Android Stripe builds | free, trial-eligible, never billed, USD | `control` monthly 7-day trial / `long_trial` yearly 30-day trial / `first_year_199` first year US$199 | Omi flag store (server, uid hash) | not in `onboarding-superwall-paywall` (either arm); waits for test 1 | Goal: Conversion | Stripe revenue per exposed account at day 45; trial starts, churn, cancellations | 300 (about 50/day at full flow) | after tests 1 and #27899 read, about Jan 20; revenue read about Mar 24 | built, PR open, rule absent |
| #27899 | `onboarding-superwall-paywall` | onboarding paywall | iOS | free, trial-eligible Stripe buyers | `control` today's paywall / `superwall` Superwall paywall | Omi flag store (enrolment %) + phone 50/50 hash | excludes tests 1, 3 and #27897 | Goal: Conversion | Stripe revenue per exposed account at day 14; trial starts, yearly share, Superwall fallback, cancellations | 780 (80/day enrolled at 50% of iOS) | Nik's OK of the screens + store build, earliest Dec 17; trial read Jan 6, revenue read Jan 20 | built, PR open, rule absent; Nik has not OK'd |
| agency | inside `superwall` arm | Superwall paywall screens | iOS | the `superwall` arm only | one challenger screen at a time against the current Superwall screen | Superwall campaign 124046 | none outside the arm; never a second arm of #27899 | Superwall agency | trial starts in Superwall; Omi reads it as a breakdown of the `superwall` arm | 780 (about 20/day each at 40/day) | after #27899 starts; about 39 days per challenger | slot reserved |
| 1 | TBD | onboarding paywall terms: trial only on yearly | iOS, Android | readers not in #27899 | control (trial on both plans) / trial on yearly only | Omi flag store (server, uid hash) | not in #27899; independent of test 3 | test 1 builder | paid subscribers per exposed account at day 14; trial starts, yearly share | 780 (about 87/day) | earliest Dec 17; trial read Dec 26, paid read Jan 9 | building |
| 3 | TBD (extends `onboarding-trial-paywall-after-connect`) | onboarding paywall placement | iOS, Android | readers not in #27899 | control (paywall at sign-up) / after pairing / at sign-up and at the end | Omi flag store (server, uid hash) | not in #27899; independent of test 1 | test 3 builder | paid subscribers per enrolled account at day 14 (exposure at enrolment, because an arm moves the paywall); trial starts | 780 (about 58/day) | earliest Dec 17; trial read Dec 31, paid read Jan 14 | building |
| 4 | TBD | monthly to yearly offer (the yearly switch prompt) | iOS, Android | active Stripe monthly payers (about 2,040) | control (today's prompt, full price) / first year US$199 | Omi flag store (server, uid hash) | owns `mobile-yearly-switch-prompt` while it runs | test 4 builder | yearly switches per exposed payer at day 30; revenue at day 30, refunds, churn | 780 (whole base at once, about 1,020) | earliest Dec 17; read Jan 16 if the base sees the offer in week 1 | building |
| 5 | TBD | cancel-flow offers | iOS, Android | accounts that start a cancel flow | control (today: 50% off 3 months, monthly payers) / new offer set | Omi flag store (server, uid hash) | independent of test 4 (check balance by test-4 arm) | cancel-flow builder | plans kept at day 30; revenue at day 60, refunds | 780 (about 21/day) | earliest Dec 17; save read Jan 23, revenue read Feb 22 | building |

Flow per day is measured, not assumed: distinct new accounts that opened the onboarding paywall,
PostHog, Dec 2-9 2026: iOS 159, Android 96. Counting device owners only, as the Dec 9 brief did
(iOS 77, Android 34), every onboarding read takes about 2.2 times as long. Cancel flows: 42 accounts
a day (Nov 25-Dec 9). Monthly payers: Stripe active subscriptions, Dec 9. 780 per arm detects a
7-point change in trial starts.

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

| Test | PostHog experiment | Flag row |
|---|---|---|
| `paywall-decline-offer` | 708246 (draft) | 1209481, inactive, 0% |
| `onboarding-superwall-paywall` | 708247 (draft) | 1209482, inactive, 0% |

Primary metric in both: Stripe revenue per exposed account, from the synced `stripestripe_invoice`
table joined to the person by email (`amount_paid`, cents). Secondary metrics and guardrails are
PostHog events (`Billing Subscription Started`, `Billing Subscription Churned`,
`Billing Subscription Cancellation Scheduled`, and each test's own events).

## Sampling

PostHog keeps a 2% sample of any event that is not exempt (`contracts/analytics/posthog.json`,
keep-list function). An experiment's exposure and outcome events must be kept in full:

- `$feature_flag_called` and every other `$` event pass.
- Names containing onboard, paywall, subscri, purchase, checkout, trial, plan, pricing, upgrade,
  signup, sign up, sign in, login or experiment pass.
- Anything else must be listed in the keep-list `events` with a reader, an estimate and
  `purpose: product`. `Retention Offer Shown` and `Retention Offer Accepted` are listed for test 5.

Check a new event before enrolment:
`python3 -c "import sys,json; sys.path.insert(0,'scripts'); import check_posthog_config as c; print(c.effective(json.load(open('contracts/analytics/posthog.json')), '<Event Name>')[0])"`
must print 100.0.
