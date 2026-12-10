# Pre-registration: Superwall paywalls (`superwall-paywalls`)

First written 2026-12-09 for the onboarding paywall only (key `onboarding-superwall-paywall`, never
given a rule). Rewritten 2026-12-10, before any account is enrolled, for the full integration: one
key, every free-reader paywall. Approved by Nik on 2026-12-09: "control = our current paywall /
onboarding, variant B = the paywall in Superwall; we decide on conversion: if Superwall converts
much better (and pays for its 1%) after a week, we move to Superwall."

**Question.** Does "paywalls served by Superwall, with the experiments its agency runs on them"
earn more per free reader than "our paywalls", by enough to pay for Superwall's 1% fee?

**The one switch.** Omi flag store boolean `superwall-paywalls`. Its rule is a rollout share and
platforms: the accounts in the experiment. The phone splits them in half by a stable hash of the
account id, `sha256("superwall-paywalls:arm:<uid>")`, first byte even = `superwall`, odd =
`control`. The backend computes the same (`utils.omi_flags.superwall_paywall_arm(uid)`).
- The `superwall` half gets its paywall from Superwall at every `PaywallRouter` opener (after
  sign-up, chat quota, held audio, usage page, settings and the rest), and the Superwall SDK is
  configured for it.
- The `control` half and every account the rule leaves out get exactly today's paywalls, and the
  SDK is never configured for them: no Superwall request leaves the phone.
- The comparison is `superwall` against `control`. `utils.omi_flags.in_superwall_paywall_layer(uid)`
  is true for the `superwall` half the rule enrolls.
- Experiments inside the enrolled share (paywall designs, copy, order) run in Superwall, set up by
  the agency in the dashboard. They are read in Superwall. Prices and trial terms are only
  today's: a 7-day free trial, today's monthly and yearly prices.

**Who can get a Superwall paywall.** A free, trial-eligible reader who buys through Stripe, has
subscription UI, on a platform in the rule. Paid readers, former subscribers (no trial),
Play-billed Android, an unknown billing provider and App Review builds keep today's paywall even
when their account is enrolled.

**Exposure and readout (PostHog).** `$feature_flag_called` with `$feature_flag = superwall-paywalls`
and response `superwall` or `control`, once per account and arm, when an eligible reader the rule
enrolls reaches a paywall opener, before Superwall is asked anything. A reader Superwall then has
nothing for stays in the `superwall` arm (intent to treat). Results: the PostHog experiment on key
`superwall-paywalls` (its flag row stays at 0% and is never used to assign). It replaces
experiment 708247 on the retired key `onboarding-superwall-paywall`, now archived. Superwall's
dashboard and Stripe are cross-checks.

**What Superwall shows.** Placement `omi_onboarding_paywall` for the paywall after sign-up,
`omi_paywall` with param `source` for every other opener, `omi_checkout_abandoned` when the reader
leaves the yearly checkout (a campaign may show a decline paywall there). The paywalls are English
only: campaigns are limited to the user attribute `omi_locale == "en"`. A reader Superwall has no
paywall for (another language, a holdout, a paused campaign, an error, a paywall that does not
load within 8 s) gets today's paywall for that opener, counted as `Superwall Paywall Fallback`.

**Money.** Superwall never charges. Its buy buttons are Purchase actions on two custom store
products, `omi_pro_yearly` and `omi_pro_monthly`. The SDK hands the purchase to the app, which
opens the shipped Stripe checkout with the catalog price and the 7-day trial, and answers
purchased, cancelled, failed or pending. Any other product id is refused. Restore runs the shipped
restore. Pro is granted and revoked by the same Stripe webhook as today. The prices on the paywall
are user attributes from our catalog (`omi_yearly_price`, `omi_monthly_price`,
`omi_yearly_per_month`, `omi_trial_days`); none is typed into the Superwall editor. The billed
amount stays the most prominent price (App Review 3.1.2).

**Android.** The Flutter plugin (2.9.0) refuses custom store products in its Android bridge before
the purchase reaches the app. Android paywalls therefore use the custom actions `omi_buy_yearly` /
`omi_buy_monthly`, which open the same checkout. iOS ignores those actions. Android has not been
run on a device: keep Android out of the rule's platforms (`--platforms ios`) until it is. Its
paywalls are separate copies in the Android app (62018): 303787 (of 303754) and 303788 (of 303755).

**Mutual exclusion.** The decline-moment paywall test refuses every account this rule reserves
(`in_superwall_paywall_layer`): the `superwall` half of the enrolled share. The decline test runs
on the rest, `control` included, as it would on today's paywalls.

**Primary metric.** Revenue per exposed free reader = trial starts × trial-to-paid × first charge
(`Upgrade Succeeded`, then `Billing Subscription Started` from the Stripe webhook), `superwall`
against `control`, same eligibility and the same exposure point on both sides.

**What control is.** Tests 1 (`paywall-trial-yearly-only`, PostHog 708394) and 3
(`onboarding-trial-paywall-after-connect`, 708395) run in the `control` half, so control is
today's paywall stack with those tests in it. Fixed before launch:
- Primary (the decision read): `superwall` against the whole `control` half, "our current mix".
  That is what Superwall would replace.
- Secondary (sensitivity only): `superwall` against control readers in the `control` arm of both
  tests (`$feature/paywall-trial-yearly-only` and `$feature/onboarding-trial-paywall-after-connect`).
  Both are reported; a disagreement is reported and does not overturn the primary.

**Volume (PostHog, 14 days to 2026-12-09, onboarding paywall only).** About 270 viewers a day;
28.6% start a trial within 24 h (iOS 34%, Android 21%). Trial to paid, Stripe, Nov 8-30 organic
trials: yearly 50%, monthly 64%. The other openers add viewers; they were not counted here.

**What can be read when.**
- Day 7: paywall view → trial start only. With about 700 to 875 onboarding readers per side the
  detectable gap is about 6 pp on a 28.6% base (80% power, two-sided α = 0.05).
- Day 14: real trial → paid for readers enrolled in week 1. This is the decision read. A lift
  smaller than about 20% needs a third week.

**Decision rule.** Move paywalls to Superwall only if, on the day-14 read:
1. revenue per exposed reader on the Superwall side is at least 10% above the rest (point estimate), and
2. the one-sided 95% lower bound of that lift is above +1% (Superwall's fee on paywall revenue), and
3. no guardrail fails.
Otherwise keep today's paywalls. A day-7 view → trial result can stop the test early only for
harm: Superwall trial starts below the rest with the two-sided 95% interval entirely below zero.

**Guardrails.** Zero double subscriptions and zero Pro-grant failures for Superwall buyers (Stripe
vs Firestore reconciliation by uid); refund rate not higher than the rest; trial → paid not lower
by more than 5 pp; `Superwall Paywall Fallback` under 5% of exposures for English readers.

**Reading Superwall's numbers.** Superwall logs `paywall_close` when our checkout page covers the
embedded paywall, before `transaction_complete`. A close followed by a transaction is a purchase,
not an abandoned paywall. When the checkout closes and the paywall is on screen again, Superwall
can log a second `paywall_open` and `paywall_close` for the same visit (seen in one of two test
purchases), so count readers or `transaction_start`, not `paywall_open` events. Superwall's revenue for these products comes from our backend's events,
not from a store receipt.

**Turning it on.** From `backend/`, with the flag store environment:
`python scripts/omi_flags.py set superwall-paywalls --active --rollout <share> --boolean --platforms ios --reason "<why>"`.
Only once the live store build contains the 50/50 arm split (#28055): an earlier build would put
every enrolled reader on Superwall with no control. Start with `--allow <uid>` and `--rollout 0`. The rollout share is the experiment's population;
half of it gets Superwall (`--rollout 100` = 50/50 of every eligible iOS reader).

**Rollback.** `python scripts/omi_flags.py set superwall-paywalls --inactive --reason "<why>"` (no
app release). A running app shows today's paywall at the next paywall open at most about 50 s
later: an enrolled answer is reused for 30 s, the backend notices a rule change within 15 s, and
one flag read is capped at 2.5 s (a failed or slow read means today's paywall). The next launch
reads the flag before it configures anything, so the SDK stays off. Nothing is stored on the phone.
Measured on the iOS simulator against a local backend on Dec 10 2026, opening a paywall every 8 s:
39.7 s and 40.7 s from the rule write to the first paywall of today's design, and the launch after
that did not configure the SDK.

**A reader Superwall has nothing for** (another app language, a holdout) is answered on the phone
before any page opens: 8 to 49 ms in the same run, then today's paywall.

**Never give `onboarding-superwall-paywall` a rule.** That key belonged to the first build
(#27921). Its paywall buttons were custom actions; paywalls 303754 and 303755 now use Purchase
actions, which that build refuses, so its readers could not buy.

**Owner.** Goal: Conversion (Nik). Created 2026-12-09. Review by 2026-12-31.
