# Experiments registry

Every running or planned test, ours and the Superwall agency's, in one table. A test that is not in
this table enrolls nobody.

## Shared rules

- Assign each account in one place and keep a control group. Default to **50/50** for A/B tests.
  A 90/10 split needs 2.78x the sample for the same precision at equal arm variances.
  Ship obvious UX and reliability fixes to 100% with guardrails.
- Keep four lanes mutually exclusive. Enrol an account in only one lane and run at most one
  active test per lane.
  1. Storefront / web
  2. Onboarding and first-7-day paywall
  3. Active-owner habit and retention
  4. Mature-payer billing and cancellation
- For monetization, pre-register D14 or D21 **net paid revenue per exposed account**. Join Stripe
  payments by `metadata.uid`, subtract refunds and disputes, and include accounts with no payments.
  Trial starts alone cannot decide a test. Use `Device Paired` within 24 hours and cancellations
  within 48 hours only to stop harm.
- Pre-register the decision rule. High-risk monetization and paywall changes require a positive
  effect with two-sided `p < 0.05` or a pre-committed sequential boundary. Low-risk UX nudges
  require Bayesian `P(lift > 0) >= 80%` and a pre-set downside limit. A small positive estimate
  that misses the bar is inconclusive.
- Keep public files to engineering contracts and pre-registration specs. Keep company numbers,
  live status, decisions and dated results in internal Shared Context (`omi/product:items`,
  `kind='experiment'`). Read live metrics with `bin/omi-exp-read`.
- Prices, paywall terms and traffic splits are Nik's call. Every arm is shown to him as a rendered
  screen, and its rule stays absent or at 0% until he says yes.
- Every new arm shows a yearly price per month first (for example "US$16.58/mo, US$199 billed
  yearly"). Nik, Dec 9 2026.
- The baseline arm reports `control` in its exposure, so PostHog compares every arm against it.
- A copy test carried by the `mobile-remote-copy` payload is a test like any other: its `test` name is the
  Key in this table ([runbook](../../app/docs/remote-copy.md)).

## Start a server-assigned experiment

New experiments are assigned by the server, not in the app. The split, the audience and each arm's
text live in the experiment's rule in the Omi flag store, so they change without an app build.

1. Add the key to `config/feature-flags.yaml` (`kind: posthog`, `lifecycle: experiment`,
   `surfaces: ["backend"]`, `posthog: {"row": "expected", "role": "readout"}`), a row in the table
   below and its pre-registration file. Nik approves prices, paywall terms and splits first.
2. In the app, add the key to `ServerExperiments.shown` and read the arm with a built-in default
   (`app/lib/services/experiments/server_experiments.dart`). Dart only, so it can ship as a Shorebird
   patch. A build without the key never joins the experiment.
3. Count, then start, from `backend/`:

```bash
python scripts/omi_flags.py --project based-hardware --database omi-flags experiment-preview <key> \
  --audience wearers --data-project based-hardware --data-database omi-uc1
python scripts/omi_flags.py --project based-hardware --database omi-flags experiment-start <key> \
  --arms control=50 test=50 --audience wearers --arm-payload 'test={"title":"..."}' \
  --data-project based-hardware --data-database omi-uc1 \
  --accept-not-live "the app reads this key through ServerExperiments" --reason "<who approved, why>"
```

- `--audience`: `all` (every app user), `owners` (proven pendant owners), `wearers` (a pendant
  recording in the last `--days`, default 7) or `new-owners` (first `--days` since the first
  connection, default 7). Narrow further with `--plans free trial paying`, `--platforms ios android`
  and `--min-build ios=1900 android=1900`.
- `--outside-paywall-test <test>=<until>` holds back accounts stored in an onboarding paywall test
  (`trial_terms`, `placement` or `hard_position`), and accounts still in onboarding that could be
  drawn into it, until that time (ISO, UTC). They join afterwards. Repeat the option for more tests.
- The start refuses an audience under 150 people a day (first-week average) unless
  `--accept-low-enrolment "<why>"` is given. The reason is kept in the rule's audit row.
- Changing `--arms` later moves only people who are not assigned yet. `--rollout 0` stops new
  enrolment and keeps every assigned arm. `--inactive` serves nobody.
- `experiment-preview` prints counts only. It does not know which share of phones run a build that
  shows the experiment or pass `--min-build`.

How it works (`backend/utils/flag_experiments.py`): the app posts the keys it can show to
`POST /v1/experiments/assignments` when it loads its flags. The first answer for an account draws
the arm (independent per key), stores it on the account and sends `$feature_flag_called` with
`$feature_flag = <key>` and `$feature_flag_response = <arm>` once, with platform and build. An arm
is served only after PostHog accepted that exposure. The app never records the exposure for these
keys.

People per day for each audience come from `experiment-preview`. Its output is a company metric: keep it
in the private run notes, not in this repository.

After the first week only people new to the audience enrol, so plan sample sizes on the first-week
total. Experiments that started before Dec 21 2026 stay where the table says.

## Tests

| Test | Key | Surface | Audience | Arms | Assigned in | Exclusions | Owner | Primary; guardrails | n per arm; flow | Start; read | PostHog | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| [Waiting Room email](../../backend/docs/experiments/waiting-room-email-24h.md) | `waiting-room-email-24h` | one email after 24 h | new mobile accounts entering the Waiting Room | 20% control / 80% email | backend experiment ledger `waiting_room_email_24h` | owners, orders, missing consent or uncertain eligibility | Goal: Conversion | hardware order within seven days, no suppressed or duplicate sends | eligible accounts | pending copy approval | Experiment Enrolled | planned, off |
| EXP-005 | `pendant-reconnect-nudge` | Home row under Today | paired pendant offline 72 h, free visible slot | holdout / treatment | existing mobile uid hash, 50/50 | same-day survey or sync alert, 30-day local cap | Goal: Churn | reconnect in 168 h, cancellation in 30 days | 552, flow unknown | 2026-12-29 | events only | Active 50/50 (SCA-11577). [Preregistration](pendant-reconnect-nudge.md). |
| Paused pendant | `paused-pendant-reminder` | one phone notification, "Omi is still paused", and Resume on Home's paused row | owners on a paying plan first, whose connected pendant has been paused for 12 hours or more | `control` today's app / `test` the notification and the button | Omi flag store, server, 50/50 | double tap set to pause; a pause that began less than 12 hours ago | Goal: Churn | accounts with no pendant audio in the 3 days after enrolment; resumed, notifications turned off | 220; flow unknown | after the screens are approved; two weeks, then 4 days | results only | Not started, no rule. [Pre-registration](paused-pendant-reminder.md) |
| 7 | `onboarding-paywall-hard-position` | Closable at start vs non-closable after pairing | New eligible iOS and Stripe Android signups from T0, including those who never pair | `soft_start` / `hard_after_connect`, 50/50 | Omi flag store, server | Both capabilities and released-version limits required. Exclude prior cohorts and other Lane 2 tests. | Goal: Conversion | D14 net paid subscription revenue per entrant. Track pairing, cancellations, refunds/disputes and checkout safety. | See [protocol](onboarding-paywall-hard-position.md#2026-12-30-addendum--hard-paywall-after-pairing) | Target Jan 5, 2027 at 18:00 UTC. Read 14 days after enrollment closes (Feb 2–9 if launched Jan 5). | 715894 (results only) | Proposal, flag off pending both launch approvals, #31693 store releases, confirmed Superwall closure and fixed creative, and Lane 2 exclusivity. |
| EXP-006 | `cancel-trial-extension` | app cancel flow: one more screen after Cancel Subscription | Stripe trial cancellers in USD on a 7 or 30-day trial, any reason, once per customer | `control` cancels at once (today) / `offer` a longer trial, 7 to 30 days or 30 to 45, counted from its start; 10/90 | Omi flag store rule read by the backend, arm by a separate uid hash | replaces `cancel-flow-offer` for whoever it enrolls | Omi's experiments consultant | paid subscription after the first invoice per exposed account; refunds, disputes | not computed | waits for Nik's yes; read 45 days after enrolment | expected | Off, no rule. [Preregistration](cancel-trial-extension.md). |
| #31568 | `cancel-paid-renewal` | Cancel Subscription, after consequences | Eligible paid USD Stripe Pro subscriptions | 10% current flow, 90% one month at $1 or one year at half price | Backend enrollment and stable account assignment | One offer at a time, shared redemption history | Experiments | Paid renewal, net revenue per account, refunds and disputes | See protocol | Review by 2027-01-28 | expected | [Preregistration](cancel-paid-renewal.md) |
| 6 | `yearly-decline-step-down` | declined yearly charge: Home payment row, two pushes, one automatic monthly charge | Stripe yearly subscribers in USD whose cycle charge (renewal or first charge after a trial) was declined | `control` today's retries / `auto_monthly` notice after Stripe's 5th failed attempt, then one automatic charge of the plan's monthly price after the 7th (payload `{"after_attempt": 7, "notice_after_attempt": 5}`) | Omi flag store, server, 50/50 | not an account with a non-control arm of test 1 or 4, or a test 5 offer taken; a moved subscription gets no test 4 or test 5 offer | Subscription | Stripe revenue per exposed account, day 30; disputes, refunds, churn | 100 | 2026-12-14 00:20 UTC | 711934 | Active, Omi rule v266 at 100% |
| #27897 | `paywall-decline-offer` | sheet after a reader leaves the yearly trial checkout | eligible Android readers at a USD Stripe checkout | `control` monthly 7-day trial / `long_trial` yearly 30-day trial / `first_year_199` | Omi flag store, server, thirds | not in #27899; starts only after test 1 reads, because test 1's `yearly_only` removes its control | Goal: Conversion | revenue per exposed account, day 45; trial starts, churn | 300 | after test 1 reads and Nik approves; Jan 31 start would put end at May 23, read Jul 7 | 708246 (draft) | merged Dec 10 (#27897), no rule |
| #27899 | `superwall-paywalls` | every free-reader paywall (after sign-up, chat quota, held audio, usage page and the other openers), drawn by Superwall | the rule's share of accounts on its platforms, size Nik's call; only free, trial-eligible Stripe buyers reading English see a Superwall paywall | the enrolled share gets Superwall / the rest keeps today's paywalls (the control) | Omi flag store rule, same hash on phone and server; no split inside the app | its accounts leave tests 1, 3 and #27897 | Goal: Conversion | revenue per exposed account, day 14; trial starts, Superwall fallback | 780 | on for iOS before 2026-12-23; iOS and Android since 2026-12-23 04:28 UTC | none (draft 708247 is obsolete) | On for 100% of iOS and Android, Omi rule v323, so there is no control share |
| agency | inside the `superwall-paywalls` share | Superwall paywall screens | accounts `superwall-paywalls` enrolls | challenger screens vs the current Superwall screen, set up in the Superwall dashboard | Superwall campaigns 124046 (`omi_onboarding_paywall`), 124075 (`omi_paywall`), 124047 (`omi_checkout_abandoned`) | never a second arm of #27899; prices and trial terms stay today's | Superwall agency | trial starts and purchases in Superwall | 780; flow is the enrolled share | after #27899 starts | none (read in Superwall) | slot reserved |
| 8 | `pro-moments` | the Omi Pro paywall when a free account uses one of ten features; the feature then does what it did before | free accounts of the app, any platform; the app shows it only while they are trial-eligible | `control` today's app / `test` the paywall, 10/90 | Omi flag store, server | exclude Test 7 (`hard_position`) and unfinished onboarding through the last #31693 enrollee’s D14 paid read; its own Superwall placement `omi_pro_moment`, so the agency's test on `omi_paywall` keeps its readers | Goal: Conversion | paid people per person who reached a moment, 21 days; second, trial starts plus purchases per assigned account, 14 days; stop signs on refunds, silent accounts and fewer recordings | see the pre-registration | after the app patch and the backend deploy | not created | Off, no rule yet. [Pre-registration](pro-moments.md) |

Superwall (`superwall-paywalls`, v323) reserves 100% of iOS and Android accounts that use Stripe.
Tests 1 and 3 ended on Dec 23, 2026, so #27897 now waits for their paid readout and Nik's approval.

## Ended tests

| Test | Key | Surface | Ended | Decided by | Outcome | Record |
|---|---|---|---|---|---|---|
| 4 | `yearly-switch-price-test` | Monthly to yearly switch offer | 2026-12-25 02:15 UTC | Nik | Successful. Goes to every eligible monthly payer: the rule names the winner in `variant`. PostHog 708396 won. | [Protocol](yearly-switch-price-test.md) |
| push | `skip-day-silence-push` | Push on the first 3 silent days | 2026-12-25 02:15 UTC | Nik | Successful. Goes to everyone in the audience through the rule's `variant`. PostHog 715739 won. | [Protocol](skip-day-silence-push.md) |
| push | `wear-trial-edu-v1` | One lesson each trial morning | 2026-12-25 02:15 UTC | Nik | Successful. Goes to every trial through the `variant` of the rule `wear-trial-morning-v1`. PostHog 714207 won. | [Protocol](wear-trial-edu-v1.md) |
| push | `wear-trial-morning-v1` | Morning reminder in the trial | 2026-12-25 02:15 UTC | Nik | Successful. Carried on by the trial lessons. PostHog 713112 won. | [Protocol](wear-trial-morning-v1.md) |
| Home quiet owner | `mobile-home-quiet-owner-row-v2` | Quiet-Omi row on Home | 2026-12-25 02:15 UTC | Nik | Successful. Every eligible owner gets the row from the build or patch that drops the control arm. PostHog 715698 won. | [Protocol](home-quiet-owner-row.md) |
| push | `wear-reactivation-v1` | Pushes and emails to owners who stopped | 2026-12-25 02:15 UTC | Nik | Unsuccessful. Rule inactive (v332). PostHog 714208 lost. | [Protocol](wear-reactivation-v1.md) |
| push | `first-week-daily-silence-push` | Push on silent days of the first week | 2026-12-25 02:15 UTC | Nik | Unsuccessful. Rule inactive (v331). PostHog 711648 lost. | [Protocol](first-week-daily-silence-push.md) |
| email | `wear-starter-email-v1`, `wear-starter-email-v2` | One extra tip by email | 2026-12-25 02:15 UTC | Nik | Unsuccessful. Replaced by the trial lessons. PostHog 713113 and 713133 lost. | [Protocol](wear-trial-morning-v1.md) |
| 1 | `paywall-trial-yearly-only` | Onboarding trial paywall terms, Android | 2026-12-23 22:38 UTC | Nik (delegated) | Stopped early: enrolment ended when `superwall-paywalls` v323 moved Android onboarding to Superwall. The rule is inactive (v325). No difference in trials within 24 h was shown. Closed Dec 25, 2026 as unsuccessful. PostHog 708394 lost. | [Protocol](paywall-trial-yearly-only.md) |
| 3 | `onboarding-trial-paywall-after-connect` | Onboarding paywall placement, Android | 2026-12-23 22:38 UTC | Nik (delegated) | Stopped early for the same reason as test 1. The rule is inactive (v324). No difference in trials within 24 h was shown. Closed Dec 25, 2026 as unsuccessful; the end position then lost in test 7. PostHog 708395 lost. | [Protocol](onboarding-trial-paywall-after-connect.md) |
| 5 | `cancel-flow-offer` | Trial and annual cancellation | 2026-12-15 20:30 UTC | Nik | Stopped early. The backend rule is inactive (v272). PostHog 708673 stopped before the day-30 readout. Closed Dec 25, 2026 as unsuccessful. Existing offers already accepted remain in effect. | [Protocol](cancel-flow-offer.md) |
| Home ai | `mobile-home-ai-card` | Connect an Agent on Home, days 2, 5, 8… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711680 closed as won. The readout at close showed no measured gain in connected hours on small samples. | [Record](home-discovery-prompts.md) |
| Home mac | `mobile-home-mac-card` | Get Omi for Mac on Home, days 3, 6, 9… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711681 closed as won. The readout at close showed no measured gain in connected hours on small samples. | [Record](home-discovery-prompts.md) |
| Home tasks | `mobile-home-tasks-card` | Unresolved tasks on Home, days 4, 7, 10… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711682 closed as won. The readout at close showed no measured gain in connected hours on small samples. | [Record](home-discovery-prompts.md) |
| EXP-001 | `DAY3_REENGAGEMENT_EMAIL_ENABLED` (experiment id `EXP-001-day3-reengagement`) | macOS day-3 re-engagement email, backend job `day3-reengagement-email-job` | 2026-12-10 | David | Killed without a confirmatory readout: interim negative, endpoint ambiguous, readout 43 days overdue. Inconclusive-negative. Prod kill switch `DAY3_REENGAGEMENT_EMAIL_KILL_SWITCH` is on, so the job enrolls and sends nobody | `backend/docs/experiments/EXP-001-day3-reengagement.md` |

## Where the numbers come from

- Counts, rates and forecasts are company metrics. They stay in the private run notes; this section keeps
  only the method.
- For tests 1 and 3, the planning estimate uses accounts that first opened the onboarding paywall on
  Android in the 14 UTC days Nov 26–Dec 9, 2026 (`Paywall Opened`, `source = onboarding`, earliest across
  platforms per account), on the basic plan, matched to a user record with no evidence of an earlier
  Stripe customer, subscription, Google Play history, Play-client cohort or paid plan.
  First viewers approximate test 3 entrants because its exposure is at consent, before the paywall.
- We compared each impression with earlier `Billing Subscription Started`
  events, UID-linked Stripe subscription starts and live Stripe customer creation times. We checked
  paid plans, promotional access, all four Play history fields and the production Play cohort in
  Firestore `omi-uc1` (Stripe mode, empty environment cohort). A customer created after the impression does
  not disqualify it. Retained Firestore snapshots and current records approximate the state at the
  impression. The full window has no event-time record of every eligibility check.
- For #27897, the estimate uses Android accounts that saw `Paywall Monthly Fallback Shown` with
  `trial = true`, once per account across paywalls, whose closest preceding Stripe subscription Checkout
  within 30 minutes was in USD. Accounts that saw `Trial Upsell Shown` saw the broader downsell and cannot
  be used as the decline denominator.
- HogQL billing joins: the default timestamp on an unmatched left join is 1970-01-01. Treat that
  value as missing when checking whether a billing event preceded the impression.
- Per-arm planning targets: test 1, 1,500 for revenue per viewer (780 detects a 7-point change in
  trial starts); test 3, 2,100 for paid subscribers per entrant; #27897, 300 for the first decision
  (300–350 planning range); test 5, 780 detects a 7-point change in plans kept.
- Test 4: live Stripe subscriptions on the monthly price that can switch.
- Original Test 7 (before #31693): accounts that first opened the onboarding paywall (`Paywall Opened`, `source = onboarding`)
  per UTC day. The baseline is first-time entrants at consent with `Billing Subscription Started`
  within 3 days. iOS Dec 19 to 21 is left out: versions 1.0.615 to 1.0.617 showed no
  paywall until the App Review hide was cleared on Dec 21 21:08 UTC.
- Test 5: Stripe cancel requests, Nov 26-Dec 9, all channels.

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

### Stripe revenue per exposed account

For experiments 708394–708396, 708673, 708246 and the obsolete 708247, start with one row per
exposed account. Sum paid `stripestripe_invoice.amount_paid` in cents inside the protocol’s
window, counting each invoice ID once. Keep exposed accounts with no invoice in the denominator.

1. Match Stripe `metadata.uid` to the signed-in exposure’s `distinct_id` (Omi UID). For subscription
   invoices, resolve the linked subscription’s metadata if the invoice has no UID.
2. Only when Stripe has no UID, match the invoice’s nonblank customer email to
   `coalesce(nullIf(person.properties.email, ''), person.properties['$email'])`. Trim and lowercase
   both sides. Skip ambiguous email matches. A different UID always rules out an email match.

The mobile adapter sends both email keys going forward. Historical profiles may have only
`$email`. The [comparison export](../../contracts/product-telemetry/posthog/experiment-comparison.hogql)
contains events only. Apply the join in the warehouse readout and check its coverage before
interpreting zero revenue.

## Sampling

The [sampling contract](../../contracts/analytics/posthog.json) defaults to 2% for unlisted events.
The keep-list stage passes `$identify`, `$set` and `$feature_flag_called` and drops `$autocapture`,
`$pageview`, `$pageleave` and `$rageclick`. Neither a `$` prefix nor words like “paywall” or
“trial” grant an exemption.

List exposure and outcome events by exact name with a reader, estimate and `purpose: product`.
Verify the effective rate across all stages, since another sampler or drop rule can still apply.
For example, `Retention Offer Shown` and `Retention Offer Accepted` are kept in full.

Check a new event before enrolment:
`python3 -c "import sys,json; sys.path.insert(0,'scripts'); import check_posthog_config as c; print(c.effective(json.load(open('contracts/analytics/posthog.json')), '<Event Name>')[0])"`
must print 100.0.
