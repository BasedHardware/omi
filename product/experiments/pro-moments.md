# Pre-registration: Omi Pro where a feature is used (`pro-moments`)

**Status: off, no rule.** Planned split: 90% test, 10% control.

**What changes.** When a free account uses one of the features below, the Omi Pro paywall opens. When
it closes, the feature does exactly what it did before. Nothing that is free becomes paid, and prices,
trial terms and discounts stay today's.

| `source` | When |
|---|---|
| `speaker_naming` | after naming a speaker, once the name is saved |
| `phone_calls` | starting a phone call, or its setup, on a plan without calls |
| `summary_template` | opening the template catalogue or creating a template |
| `regenerate_summary` | regenerating a summary, from the account's second time |
| `export` | exporting a transcript |
| `chat_attachment` | adding a photo or file in chat |
| `task_integration` | exporting tasks, or connecting a task app |
| `calendar` | connecting Google Calendar or the phone's calendar |
| `daily_recap` | leaving a daily recap |
| `transcript_tab` | moving from the transcript to the summary after 3 seconds of reading |

Two of these are really limited on the free plan: recognising other people's voices and phone calls.
The paywall never says that any other one needs Pro. The phone-call screens are hidden in the app
today: while `PhoneCallsFeature` hides them there is no offer, whatever route still reaches them.

**Only where the feature can do its work.** No paywall, and the moment is not used up, when the phone is
offline, no task app is connected or its state cannot be read, the tasks are exported already, the phone
refuses the camera (iPhone), calendar or reminders, the export file cannot be written, a transcript,
summary or recap is empty, the summary cannot be written again, or a name was not saved.

**Arms.** `control` 10%: today's app. `test` 90%: the paywall. The server assigns and records the
exposure (`$feature_flag_called`) once, when a build that knows the key first asks.

**Reaching a moment.** In both arms the app sends `$experiment_exposure` with `source` where the paywall is
allowed, once per moment, account and phone, whether or not a paywall then opens. PostHog keeps the event
at 100%. Its copies of `$feature_flag_called` have no `source`. Only a person's first moment compares the
arms: the paywall it opens in `test` holds back that arm's later moments.

**Audience.** Free plan at assignment. Exclude accounts in Test 7
(`users.paywall_tests.hard_position`) and accounts still in onboarding through the full
[#31693 paid readout](onboarding-paywall-hard-position.md#2026-12-30-addendum--hard-paywall-after-pairing).
Before launch, set `--outside-paywall-test hard_position=<UTC-cutoff>` to a time after the last
enrollee’s D14 window closes.
If enrolment moves, extend the cutoff before it expires. Keep Pro Moments off if the rule cannot
cover the full window.

**Who sees it in the test arm.** Only a free, trial-eligible account that finished onboarding. Never a
paid, trialing or prepaid account, never where subscription screens are hidden, never while something
deleted can still be undone, and never during a recording the person started:

- a phone recording, or an Omi or system call that is connecting, ringing or active;
- a recording kept on the pendant, one that is paused, one its wearer resumed in the app, and any
  recording of an owner whose double tap starts and pauses it;
- anything on the live transcript, and while a pendant update installs;
- a watch or any other source, and any state the app does not know.

**Omi worn in the background.** Such a recording does not hold the paywall back where the arm's payload
lists the platform: `allow_background_wear`, any of `ios` and `android`. Without the field it does. Both
arms get the same list, or owners wearing their Omi would be counted in one arm only. A
platform is listed only after a phone check on it: the paywall open for about 3 minutes, closed once
and paid once in the sandbox, with no gap in the saved audio and no split conversation. Owner: Goal:
Conversion; the key goes away with this experiment, by Jan 30 2027.

**Limits, per account and phone.** Each moment once. None within 24 hours of any other paywall, so at
most one a day, and a closed paywall ends it for that session. So does an offer put away on Home (the
free-minutes row, the new-owner row) or on the new-owner sheet. At most 4 in 30 days. Phone calls have the
same limits. A decision that takes over 1.5 seconds, or fails, lets the feature go on without a paywall.

**Paywall.** Superwall's own placement `omi_pro_moment` with `source`. While that placement is off or
its paywall does not load in 1.5 seconds, the app's own trial paywall opens instead.

**Primary metric.** Paid people per person who reached a moment: a first charge above zero within 21 days of
their first moment (the 7-day trial, then the charge). PostHog says who reached a moment and in which arm
([query](../../contracts/analytics/consumers/pro-moments.hogql)). Stripe says who paid, by `metadata.uid` on
the subscription: `Billing Subscription Started` is sent when the trial starts, and nothing when it turns into
a charge. Google Play sales are off and there are none through Apple. `scripts/product-telemetry/pro_moments_paid.py`
joins the two and prints counts only, with the trials, the refund stop sign and the 95% interval.

**Second.** Trial starts plus purchases per assigned account in the 14 days after assignment, counting
every assigned account, also those that never met a moment. Source: Stripe.

**Also read.** Paid subscriptions and revenue, cancellations, refunds, app opens per account and
connected hours per account, all per assigned account; paywalls opened by `source` (`Paywall Opened`),
descriptive only. For these the event also carries `has_omi` (an Omi is saved on the phone) and
`omi_recording` (it was recording when the paywall opened), to report wearers separately.

**Read.** Per arm, people whose first moment is at least 21 days old (second metric: accounts assigned at
least 14 days earlier). Report the 95% interval next to the difference; it does not decide. With 10% in
control the smaller arm sets the precision. First read 14 days after the start (trial starts); paid read
from day 21.

**Known limits**
- On a platform that `allow_background_wear` does not list, an owner whose Omi is connected counts as
  recording, so owners wearing it see few of these.
- The limits are stored on the phone: a reinstall or another phone starts them again, and that phone can
  report a moment a second time. The readout counts an account once, at its first moment.
- Trial eligibility is checked when the moment comes, not at assignment.
- The first tap after an app start can miss the offer: when prices take longer than 1.5 seconds the person's
  action goes on without it. The moment is not used up, so a later tap can still open it.
- App builds older than the store build that carries the `source` names report the later funnel steps
  (`Upgrade Plan Selected`, `Checkout Opened`) as `unknown`. `Paywall Opened` has the real name.
- If another page (a notification, the firmware dialog) opens during the up to 1.5 seconds the paywall loads,
  the paywall can count as shown underneath it.
- Trial starts leave out prepaid terms by the marks on their first invoice. A few prepaid terms have the mark
  only on the subscription, which the script does not read; they count as trials. Paid people are not affected.

**Stop signs.** Checked by Goal: Conversion: the last one daily from the first hour after the start, refunds
and disputes weekly from the first charge, the others weekly from day 14. Any one of them that
has a limit ends the test. The rates before the start are kept with the team, not in this file.

| Sign | Stops at | Not before | Source |
|---|---|---|---|
| Refunds and disputes | above 25% of the first charges of `test` accounts that reached a moment, from 40 first charges on; above 15% from 100 on | 40 first charges | Stripe, `pro_moments_paid.py` (`amount_refunded`, `disputed`) |
| Disputes alone | no limit, read next to the line above: too rare to judge at 100 charges | - | Stripe, `pro_moments_paid.py` (`disputed_charges`) |
| Refund requests | at least 10 `test` accounts that reached a moment asked Support for an Omi Pro refund within 14 days of their first charge, and that is at least 5 per 100 new payers above the comparison: `control` once it has 100 payers, until then the rate before the start. Each person once. Read together with refunds paid; either sign ends the test on its own | 10 people | Support, requests matched to the arm |
| Accounts gone silent (uninstalled or stopped opening Omi) | share of assigned accounts with no app open in days 8 to 14 at least 5 points higher in `test`, 95% interval above zero | 430 `control` and 3,870 `test` accounts, each 14 days in | `App Session Started`, kept at 100% |
| Fewer recordings | conversations per assigned account in 14 days at least 10% lower in `test`, 95% interval below zero | 800 `control` and 7,200 `test` accounts, each 14 days in | Firestore `omi-uc1`, `users/{uid}/conversations` by `created_at` |
| Less wear, Omi owners | connected hours per owner in 14 days at least 20% lower in `test`, 95% interval below zero | 200 `control` and 1,800 `test` owners, each 14 days in | `Mobile Device Health Daily`, kept at 100% |
| The paywall breaks the app | a crash in it, or a feature that does not go on after it closes | 1 person, confirmed | Crashlytics, Support |

App stores do not report an uninstall per account, so a silent account stands for it. "Not before" is the
number at which a gap of that size leaves zero outside the 95% interval, at 10/90. The refund limits were
simulated against the rate before the start, with repeated readings, so that chance alone rarely reaches
them. Refunds and disputes keep coming in after the charge, so charges younger than a month
(`young_first_charges`) are compared with charges of the same age. Both limits count all first charges,
whatever their age. Recordings use the spread of wear until `control` gives its own.

**Close.** At the end of the read, one of two. Successful: more paid people per person who reached a moment
in `test` than in `control`, however small the difference, and no stop sign; everyone gets it. Unsuccessful:
the same or fewer, or a stop sign; the paywall goes away. To stop, set the rule inactive: `omi_flags.py ... set pro-moments --inactive`. The
app returns to `control` at its next read, at most 15 minutes of use later.
