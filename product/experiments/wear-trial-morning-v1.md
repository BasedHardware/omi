# Morning reminder and first week email

**Closed 2026-12-25 by Nik: successful, goes to everyone.** The outcome is in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

**Superseded on 2026-12-17 (Nik).** The morning reminder is now the always-on trial education
sequence, [`wear-trial-edu-v1`](wear-trial-edu-v1.md): the roster is rolling since 2026-12-17
18:55 UTC (every current eligible trial, not the frozen 566), the copy changed to day-indexed
lessons when that change was deployed, the 515 a day limit became 4,000, and the 28 days of
missed-day pushes after the trial are gone. Owners whose trial started before 2026-12-18 00:00 UTC
keep this key and their arm; read this cohort only up to the copy change. The text below is the
original registration and is kept for that readout.

Nik approved these two independent experiments on 2026-12-15. Neither changes a subscription.
Before the first push, Nik requested 90% test and 10% control for both channels.
Assignments are independent and stable. The controls keep existing messages.
PostHog receives $feature_flag_called with the arm on assignment. Its flags have zero targeting.
A person in both experiments counts in both. Report overlap by arm before reading lift.

## Morning reminder

The notifications job reads the backend-only Omi rule `wear-trial-morning-v1` in the existing
10:00 local silent-device pass. A missing or inactive rule leaves that pass unchanged. The arm is
`control` for SHA-256 membership keys below floor(2^256 / 10), otherwise `test`.
The launch cohort is frozen at 566 renewing Stripe trials with matching customer, subscription,
proven phone-relayed pendant recording, timezone and token. Assignment occurs on the first eligible
trial morning. The 51 control and 515 test accounts are upper bounds. Exclude lost eligibility
before dispatch. Keep every assigned owner in the readout, including failed deliveries.

The operator refreshes one private document in the named flag database, path
`wear_experiments/wear-trial-morning-v1`. The field `as_of` is UTC Unix seconds. Each `members`
key is SHA-256 of uid, a colon and the current subscription ID. Its value is the live trial
start and end as Unix seconds. The operator rechecks the frozen membership against Stripe and
Firestore each refresh and omits cancelled, paused, expired, mismatched and opted-out accounts.
Only renewing conversions on the same subscription stay for 28 days after trial. The job skips
the experiment for missing, future or 90-minute-old data. No Stripe credentials in the job.
Read budget is one point read per active pass, at most 96 scheduled reads per day.

Test uses seven rotating practical tips during trial. All test reminders use one shared
notification slot per account and expire in the delivery queue after one hour. A Redis claim limits this to once per local
date, at least 20 hours apart and at most 515 daily trial attempts per UTC day. Each attempt holds
the existing seven-day silent push cooldown. After trial, only the existing 24–72 hour window
can qualify. Test also requires an entire missed local day and no recent upload or listen signal.
Control keeps the existing 24–72 hour copy and cadence. No simultaneous first-week or skip-day
experiment. `Wear Morning Push Experiment Result` records treatment, daily and FCM acceptance,
which does not prove a screen impression. Disable the Omi rule to stop experimental sends.

## First week email

The initial `wear-starter-email-v1` delivery pilot remains at five controls and five test owners.
Keep these ten out of `wear-starter-email-v2` and report the two waves separately.
Omi Support assigns new eligible owners by a stable 90/10 account hash before sending.
The consented audience consists of recent trial or
paid starts with pendant evidence. Existing mail continues in both arms. Test adds one email
about remembering commitments. Remove suppressions and overlapping sends before dispatch.
Record both arms before delivery. Use acceptance and delivery receipts separately. Stop at
the sender. Never rerandomize a trial on conversion.

## Decision

Compare mean hours per assigned owner including zeroes for local days 1–7 after first assignment.
Deduplicate Mobile Device Health Daily by person and date, take the latest connected_time_fraction
times 24 and allow three days for late uploads. This is connected time. Check actual recording
days, missing telemetry by arm and connected time without audio before attributing a wear gain.
Check daily for duplicate or wrong-arm treatment, opt-outs and cancellations. Stop for a wrong-arm
send or duplicate. Review safety on day seven, then read the mature cohort once. Require a positive
lower 95% confidence bound on the difference in means with no safety regression to expand.
Report an inconclusive result when underpowered. No automatic widening of either mailing list.
