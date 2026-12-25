# Pre-registration: Omi Pro where a feature is used (`pro-moments`)

**Status: off, no rule.** Nik ordered it on Dec 25 2026: look at every place where Fieldy and Pocket
offer Pro when a feature is switched on or the customer wants something, and do the same, at 90% test
and 10% control.

**What changes.** When a free account uses one of the features below, the Omi Pro paywall opens. When
it closes, the feature does exactly what it did before. Nothing that is free becomes paid, and prices,
trial terms and discounts stay today's.

| `source` | When |
|---|---|
| `speaker_naming` | after naming a speaker |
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
today (`PhoneCallsFeature`), so `phone_calls` has no readers until they come back.

**Arms.** `control` 10%: today's app. `test` 90%: the paywall. The server assigns and records the
exposure (`$feature_flag_called`) once, when a build that knows the key first asks.

**Audience.** Free plan at assignment. Accounts stored in the onboarding paywall test
(`users.paywall_tests.hard_position`), and accounts still in onboarding, are not assigned before
Jan 8 2027 00:00 UTC, because this paywall would spoil that test's paid read.

**Who sees it in the test arm.** Only a free, trial-eligible account that finished onboarding. Never a
paid, trialing or prepaid account, never where subscription screens are hidden, never while a pendant,
the phone or a call is recording, and never while something deleted can still be undone.

**Limits, per account and phone.** Each moment once. None within 24 hours of any other paywall, so at
most one a day. At most 4 in 30 days. The phone-call limit is outside all three: it opens on each tap.
A decision that takes over 1.5 seconds, or fails, lets the feature go on without a paywall.

**Paywall.** Superwall's own placement `omi_pro_moment` with `source`. While that placement is off or
its paywall does not load in 1.5 seconds, the app's own trial paywall opens instead.

**Primary metric.** Trial starts plus purchases per assigned account in the 14 days after assignment,
counting every assigned account, also those that never met a moment. Source: `Billing Subscription
Started` and Stripe.

**Also read.** Paid subscriptions and revenue, cancellations, refunds, app opens per account and
connected hours per account, all per assigned account; paywalls opened by `source` (`Paywall Opened`),
descriptive only.

**Read.** Per arm, accounts assigned at least 14 days earlier. With 10% in control the smaller arm sets
the precision, so report the interval and read a gap that crosses zero as "not shown". First read 14
days after the start; paid read once those trials have ended.

**Known limits**
- An owner whose Omi is connected counts as recording, so owners wearing it see few of these.
- Trial eligibility is checked when the moment comes, not at assignment.
- App builds older than the store build that carries the `source` names report them as `unknown` in
  `Paywall Opened`. Superwall and the checkout still get the real name.

**Stop.** Set the rule inactive: `omi_flags.py ... set pro-moments --inactive`. The app returns to
`control` at its next read, at most 15 minutes of use later. Stop early on more refunds or
cancellations per account, fewer app opens, or a crash in the paywall.
