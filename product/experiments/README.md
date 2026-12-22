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

People per day, first-week average, Dec 21 2026 (`experiment-preview`, production):

| Audience | First day | First week | Per day |
|---|---|---|---|
| all app users | 7,301 | 12,868 | 1,838 |
| owners | 5,937 | 9,198 (8,897 to 9,485) | 1,314 |
| wearers, last 7 days | 3,963 | 5,096 (4,781 to 5,417) | 728 |
| new owners, first 7 days | 884 | 1,090 (922 to 1,285) | 156 |

After the first week only people new to the audience enrol, so plan sample sizes on the first-week
total. Experiments that started before Dec 21 2026 stay where the table says.

## Tests

| Test | Key | Surface | Audience | Arms | Assigned in | Exclusions | Owner | Primary; guardrails | n per arm; flow | Start; read | PostHog | Status |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `paywall-trial-yearly-only` | onboarding trial paywall terms | eligible Android onboarding viewers (below) | `control` trial on both plans / `yearly_only` | Omi flag store, server, 50/50 | not in #27899 or #27897; independent of test 3; test 5 must not offer `yearly_only` accounts the switch to monthly | tests 1/3 builder (#27917) | revenue per exposed reader, day 14; cancellations, churn, refunds | 1,500; estimated 95.6/day, 47.8/arm/day at 100% | 2026-12-17 22:31:12 UTC, estimated end Jan 18, read Feb 1 | 708394 (results only) | Active, Omi rule v283 at 100% of eligible accounts. Android 1.0.615 (1835) was at 50% on Google Play at launch. |
| 3 | `onboarding-trial-paywall-after-connect` | onboarding paywall placement | eligible Android onboarding entrants (below) | `control` at sign-up / `after_connect` / `both` | Omi flag store, server, thirds | not in #27899; independent of test 1 | tests 1/3 builder (#27917) | revenue per enrolled account, day 21 (exposure at enrolment, an arm moves the paywall); trial starts | 2,100; estimated 95.6/day, 31.9/arm/day at 100% | 2026-12-17 22:35:12 UTC, estimated end Feb 21, read Mar 14 | 708395 (results only) | Active, Omi rule v284 at 100% of eligible accounts. Android 1.0.615 (1835) was at 50% on Google Play at launch. |
| 7 | `onboarding-paywall-hard-position` | onboarding paywall: with or without a close, after sign-up or after the last step | eligible onboarding entrants on iOS (including Superwall's share) and Stripe Android | `control` soft at the start (today) / `hard_start` / `soft_end` / `hard_end`; weights in the rule payload | Omi flag store, server, quarters | takes placement from test 3 (its rule goes off at launch); independent of test 1; uniform over the agency's Superwall designs; never a version above the payload's `max_version` for its platform (a build under App Review) | Goal: Conversion | accounts starting a trial or paid subscription per exposed entrant, day 7; paid invoice day 21, yearly starts, revenue; onboarding completed, connected hours, 48 h cancellations, refunds and disputes | 1,300 for the two main effects, 2,600 per arm for pairs; 324/day, 81/arm/day (iOS 56, Android 25) | when a store build with the app side is live on each platform and the launch owner creates the rule; main effects about 16 days later plus 7 | none yet (the launch owner creates it) | built, not enrolling: no rule. [Pre-registration](onboarding-paywall-hard-position.md) |
| 8 | pairing-gated-annual-trial | annual trial start timing | eligible new Stripe trial accounts assigned before pairing | control current annual trial / after_pairing annual trial starts only after successful pairing | Omi flag store, server, 90/10 | same annual price, consent, duration and 48-hour reminder; no automatic expansion | Goal: Churn | net retained cash per assigned account at 51-day maturity; annual conversion, pairing, switches, cancellations and refunds per billed account | Release records assignment-close and calendar readback dates before activation | no rule yet | built, not enrolling. Pre-registration: pairing-gated-annual-trial.md |
| 4 | `yearly-switch-price-test` | monthly to yearly switch offer (Home, Settings, Plans & Billing) | eligible Stripe monthly payers: 1,097 today, plus new ones | `control` today's offer / `first_year_199` / `holdout` no offer | Omi flag store, server, thirds | owns `mobile-yearly-switch-prompt` while it runs; report test 5 by test 4 arm | test 4 builder (#27909) | revenue per exposed payer, day 60 and 90; switch rate day 30; churn, refunds | about 366 at once | when a store build with #27909 is live: 1.0.608, Dec 15 train at the earliest, planning date Dec 17; switch read Jan 16; revenue read Feb 15 and Mar 17 | 708396 (draft) | merged Dec 10 (#27909), no rule; the client is in 1.0.608 (iOS 1751, in App Store review since Dec 12) |
| 6 | `yearly-decline-step-down` | declined yearly charge: Home payment row, two pushes, one automatic monthly charge | Stripe yearly subscribers in USD whose cycle charge (renewal or first charge after a trial) was declined; about 5.8 a day | `control` today's retries / `auto_monthly` notice after Stripe's 5th failed attempt, then one automatic charge of the plan's monthly price after the 7th (payload `{"after_attempt": 7, "notice_after_attempt": 5}`) | Omi flag store, server, 50/50 | not an account with a non-control arm of test 1 or 4, or a test 5 offer taken; a moved subscription gets no test 4 or test 5 offer | Subscription | Stripe revenue per exposed account, day 30; disputes, refunds, churn | 100; about 2.9/arm/day at 100% | not scheduled; needs Nik's yes, the app build and `invoice.payment_failed` on the live webhook endpoint | not created | built, no rule |
| #27897 | `paywall-decline-offer` | sheet after a reader leaves the yearly trial checkout | eligible Android readers at a USD Stripe checkout | `control` monthly 7-day trial / `long_trial` yearly 30-day trial / `first_year_199` | Omi flag store, server, thirds | not in #27899; starts only after test 1 reads, because test 1's `yearly_only` removes its control | Goal: Conversion | revenue per exposed account, day 45; trial starts, churn | 300; estimated 8.1/day across paywalls (2.7/arm), of which 6.0/day followed onboarding (2.0/arm) | after test 1 reads and Nik approves; Jan 31 start would put end at May 23, read Jul 7 | 708246 (draft) | merged Dec 10 (#27897), no rule |
| #27899 | `superwall-paywalls` | every free-reader paywall (after sign-up, chat quota, held audio, usage page and the other openers), drawn by Superwall | the rule's share of accounts on its platforms, size Nik's call; only free, trial-eligible Stripe buyers reading English see a Superwall paywall | the enrolled share gets Superwall / the rest keeps today's paywalls (the control) | Omi flag store rule, same hash on phone and server; no split inside the app | its accounts leave tests 1, 3 and #27897 | Goal: Conversion | revenue per exposed account, day 14; trial starts, Superwall fallback | 780; at 50% of iOS about 78/day on the Superwall side from onboarding, other openers not counted | not started, needs Nik's yes | none (draft 708247 is obsolete) | built, no rule |
| push | `wear-trial-morning-v1` | 10:00 local | frozen renewing trial owners | control usual / test daily in trial, then missed days | server 10/90 | see [rules](wear-trial-morning-v1.md) | MUX | 7-day hours, opt-outs and cancellations | up to 51 / 515 | first eligible trial morning | 713112 | superseded 2026-12-17 by `wear-trial-edu-v1`; trials started before 2026-12-18 UTC keep this key |
| push | `wear-trial-edu-v1` | one lesson push every trial morning, 10:00 local | every renewing Stripe trial owner on the rolling roster whose trial starts at or after 2026-12-18 00:00 UTC | `control` usual reminders / `test` one day-indexed lesson a day until the trial ends | server, 10/90 by `sha256("wear-trial-edu-v1:" + uid) % 100 < 10`, shared with the Support email sequence | see [rules](wear-trial-edu-v1.md) | MUX / Nik | connected hours per assigned owner, local days 1 to 7; opt-outs, lost tokens, cancellations | every new trial; roster under 3,000 | 2026-12-18; rolling | created by the wear-ops owner | gated by Omi rule `wear-trial-morning-v1` |
| push | `wear-reactivation-v1` | a push at 72 hours without a pendant recording, 4 days later, 7 days after that, then every 14 days, 10:00 local | every proven pendant owner, any plan, whose newest pendant recording ended 72 hours ago or more | `control` no push / `test` the sequence (what is new, Omi for Mac, ChatGPT and Claude, then a rotation) until a new pendant recording | server, 10/90 by `sha256("wear-reactivation-v1:" + uid) % 100 < 10`, shared with the Support email sequence | owners the first-week experiment enrolls, in its days; a day another wear push went; accounts whose audio reached the server without a conversation; see [rules](wear-reactivation-v1.md) | MUX / Nik | share of exposed owners who record with the pendant again within 14 and 30 days; connected hours; lost tokens and notification opt-outs | about 21,000 at launch, then every owner who stops | when the rule is set to `on`; always on | created by the wear-ops owner | built; Omi rule `wear-reactivation-v1` (dry run, then on, daily cap in its payload) |
| email | `wear-starter-email-v1` | email | consented pendant owners starting trial or paid | control usual / test one extra tip | Support 50/50 | see [rules](wear-trial-morning-v1.md) | Support | 7-day hours, opt-outs and cancellations | pilot 5 / 5 | assignment + 7 full days | 713113 | gated by sender |
| email | `wear-starter-email-v2` | email | new consented pendant owners outside the pilot starting trial or paid | control usual / test one extra tip | Support 10/90 | see [rules](wear-trial-morning-v1.md) | Support | 7-day hours, opt-outs and cancellations | frozen at dispatch | assignment + 7 full days | 713133 | gated by sender |
| push | `first-week-daily-silence-push` | push notification on each silent day of a new owner's first week | new owners in days 1 to 7 after their first pendant conversation, any plan | `control` no new push / `test` one push at 10:00 local on each silent day, at most 6 | Omi flag store, server, 50/50 | accounts whose audio reached the server without a conversation; a `test` account gets no 24 to 72 h silent-device push on a day this rule serves it, nor within 7 days of its push | MUX / Nik | accounts with a visible conversation within 24 h after their first due moment (any row within 24 h secondary); days with a conversation in days 1 to 14; notification opt-outs | 778; about 225/arm on day 1, then 33/arm/day at 100% (replay 2026-12-13) | when Nik switches it on; read after about 19 days of enrolment plus 15 days | not created | built, dry run in prod, no rule |
| push | `skip-day-silence-push` | push notification on each of the first 3 silent days after an owner past their first weeks stops wearing the pendant | owners past day 14 after their first pendant conversation who wore the pendant this week, any plan, not connected without a conversation | `control` today's pushes (paid keep the 24 to 72 h push) / `test` one push at 10:00 local on silent days 1 to 3, replacing the 24 to 72 h push | Omi flag store, server, 50/50 | the first-week rule's days and its day-14 outcome's; accounts whose audio reached the server without a conversation; a `test` account gets no 24 to 72 h push on a day this rule serves it, nor within 7 days of its push | MUX / Nik | accounts with a visible pendant conversation within 24 h after their first due moment (any pendant row within 24 h secondary); days with a pendant conversation in 7 days; app activity after the first silence, push tokens | 1,037 to 1,437; about 275/arm on day 1, then 66/arm/day at 100% (replay 2026-12-13) | when Nik switches it on; 13 to 19 days of enrolment plus 8 days | not created | mode on in prod since 2026-12-21, no rule |
| agency | inside the `superwall-paywalls` share | Superwall paywall screens | accounts `superwall-paywalls` enrolls | challenger screens vs the current Superwall screen, set up in the Superwall dashboard | Superwall campaigns 124046 (`omi_onboarding_paywall`), 124075 (`omi_paywall`), 124047 (`omi_checkout_abandoned`) | never a second arm of #27899; prices and trial terms stay today's | Superwall agency | trial starts and purchases in Superwall | 780; flow is the enrolled share | after #27899 starts | none (read in Superwall) | slot reserved |

| Home quiet owner | `mobile-home-quiet-owner-row-v2` | quiet-Omi row (No recordings in 5 days) for owners not paying monthly | owners whose paired Omi is offline with no conversation in 5 days, plan read and not a paid monthly price | `control` today's Home / `test` shows the row | Omi flag store and independent account split, 50/50 | paying monthly readers keep the row outside the test; earlier prompts and the discovery cards have priority | MUX / Nik | mean connected hours per exposed account, 14 days; conversations per account, Home crash-free sessions | measure on qualifying builds | first qualifying public build | pending | [pre-registration](home-quiet-owner-row.md) |

Superwall (#27899, v244) reserves 100% of iOS, including fallback paywalls. Tests 1 and 3
independently split eligible Android accounts that use Stripe, so the same account can enter both.
The server excludes Play billing clients. Both PostHog flags stay at 0%. #27897 waits until test 1
has been read.

The forecasts for tests 1 and 3 assume full eligible traffic from Dec 17 and include the outcome
window after the last enrolment. Slower build adoption pushes the dates back. A Feb 2 start for
#27897 would put its end at May 25 and read at Jul 9. Test 4 retains its separate Dec 17 assumption.

## Ended tests

| Test | Key | Surface | Ended | Decided by | Outcome | Record |
|---|---|---|---|---|---|---|
| 5 | `cancel-flow-offer` | Trial and annual cancellation | 2026-12-15 20:30 UTC | Nik | Stopped early. The backend rule is inactive (v272). PostHog 708673 stopped before the day-30 readout. Existing offers already accepted remain in effect. | [Protocol](cancel-flow-offer.md) |
| Home ai | `mobile-home-ai-card` | Connect an Agent on Home, days 2, 5, 8… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711680 closed as won. The readout at close showed no measured gain in connected hours on small samples: agent 36 test vs 35 control. | [Record](home-discovery-prompts.md) |
| Home mac | `mobile-home-mac-card` | Get Omi for Mac on Home, days 3, 6, 9… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711681 closed as won. The readout at close showed no measured gain in connected hours on small samples: Mac 33 test vs 28 control. | [Record](home-discovery-prompts.md) |
| Home tasks | `mobile-home-tasks-card` | Unresolved tasks on Home, days 4, 7, 10… | 2026-12-21 | Nik | Closed as successful and shipped to every eligible account by Nik's decision. No control arm from the build or patch that carries this change; the Omi rule stays at 100% as the kill switch. PostHog 711682 closed as won. The readout at close showed no measured gain in connected hours on small samples: tasks 100 test vs 107 control. | [Record](home-discovery-prompts.md) |
| EXP-001 | `DAY3_REENGAGEMENT_EMAIL_ENABLED` (experiment id `EXP-001-day3-reengagement`) | macOS day-3 re-engagement email, backend job `day3-reengagement-email-job` | 2026-12-10 | David | Killed without a confirmatory readout: interim negative, endpoint ambiguous, readout 43 days overdue. Inconclusive-negative. Prod kill switch `DAY3_REENGAGEMENT_EMAIL_KILL_SWITCH` is on, so the job enrolls and sends nobody | `backend/docs/experiments/EXP-001-day3-reengagement.md` |

## Where the numbers come from

- For tests 1 and 3, in the 14 UTC days Nov 26–Dec 9, 2026, 1,364 accounts first opened the
  onboarding paywall on Android (`Paywall Opened`, `source = onboarding`, earliest across platforms
  per account). All reported the basic plan. Of these, 1,339 matched a user record with no evidence
  of an earlier Stripe customer, subscription, Google Play history, Play-client cohort or paid plan.
  The other 25 had no matching record and are excluded. The planning estimate is 1,339 / 14 = 95.6/day.
  First viewers approximate test 3 entrants because its exposure is at consent, before the paywall.
- We compared each impression with earlier `Billing Subscription Started`
  events, UID-linked Stripe subscription starts and live Stripe customer creation times. We checked
  paid plans, promotional access, all four Play history fields and the production Play cohort in
  Firestore `omi-uc1` (Stripe mode, empty environment cohort). A customer created after the impression does
  not disqualify it. Retained Firestore snapshots and current records approximate the state at the
  impression. The full window has no event-time record of every eligibility check.
- For #27897, 159 Android accounts saw `Paywall Monthly Fallback Shown` with `trial = true`, once per
  account in the window across paywalls. Of 157 with a user record, none had evidence of prior
  billing, Play history, a Play-client build/cohort match or an outside new-owner window. The
  closest preceding Stripe subscription Checkout within 30 minutes on the same account was USD
  for 113 and another currency for 42. Two had no match. The forecast counts the 113 USD matches
  (8.1/day). Of those 113, 84 followed an onboarding opener in the same session (6.0/day, 2.0/arm/day).
  At that onboarding-only rate, 300/arm takes 150 days: a Jan 31 start ends Jun 30 and reads Aug 14.
  Across paywalls, 83 of the 113 fell in
  the final seven days. The 1,018 first Android onboarding `Trial Upsell Shown` accounts saw the
  broader downsell and cannot be used as the decline denominator.
- HogQL billing joins: the default timestamp on an unmatched left join is 1970-01-01. Treat that
  value as missing when checking whether a billing event preceded the impression.
- Per-arm planning targets: test 1, 1,500 for revenue per viewer (780 detects a 7-point change in
  trial starts); test 3, 2,100 for paid subscribers per entrant; #27897, 300 for the first decision
  (300–350 planning range); test 5, 780 detects a 7-point change in plans kept.
- Test 4: Stripe live, Dec 9: 1,341 on the monthly price, 1,097 can switch today.
- Test 7: accounts that first opened the onboarding paywall (`Paywall Opened`, `source = onboarding`)
  per UTC day: iOS 222 (Dec 12 to 18, 1,556 in 7 days), Android 102 (Dec 12 to 20, 916 in 9 days).
  Baseline: 486 of 2,389 first-time entrants at consent in Dec 12 to 18 had `Billing Subscription
  Started` within 3 days. iOS Dec 19 to 21 is left out: versions 1.0.615 to 1.0.617 showed no
  paywall until the App Review hide was cleared on Dec 21 21:08 UTC.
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

All six experiments (708394-708396, 708673, 708246 and the obsolete 708247) use Stripe revenue per
exposed account as the primary metric: the synced `stripestripe_invoice` table joined to the person by email (`amount_paid`, cents).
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
