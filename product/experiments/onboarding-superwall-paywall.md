# Pre-registration: Superwall onboarding paywall (`onboarding-superwall-paywall`)

Written 2026-12-09, before any account is enrolled. Approved by Nik on 2026-12-09: "control = our
current paywall / onboarding, variant B = the paywall in Superwall; we decide on conversion: if
Superwall converts much better (and pays for its 1%) after a week, we move to Superwall."

**Question.** Does "Superwall paywall + its iteration speed" convert new owners better than "our
paywall", by enough to pay for Superwall's 1% fee? The arm is the Superwall screen plus the
experiments Superwall can run on it without an app release.

**Arms.** Omi flag store boolean `onboarding-superwall-paywall` enrolls accounts (rollout %); the
phone splits enrolled accounts 50/50 by `sha256("onboarding-superwall-paywall:arm:<uid>")`.
- `control`: today's trial paywall (`TrialPaywallPage`), unchanged, with its monthly fallback.
- `superwall`: the Superwall placement `omi_onboarding_paywall`, embedded in the app. Same plans, prices
  and 7-day trial as control; the yearly tile shows the billed amount most prominently, the
  per-month figure smaller under it, as ours does (App Review 3.1.2). It has the same feature list,
  quotes, plan tiles and footer as the lower half of our page, and none of its top part: no
  carousel, no day timeline, headline "Try Omi Pro free for 7 days", button "Start free trial".
  Element-by-element differences: the run README linked from the PR. Its buttons
  fire custom actions that open the shipped Stripe checkout with the catalog price and the 7-day
  trial. A yearly checkout the reader backs out of registers `omi_checkout_abandoned`, where a
  Superwall campaign may show a decline paywall. A paywall that cannot load within 8 s is replaced
  by today's trial page (intent-to-treat: the reader stays in `superwall`).
Everything after the paywall (the 30-day downsell, the new-owner close offer) is the same in both.

**Unit and eligibility.** An account shown the onboarding paywall that is free, trial-eligible,
buys through Stripe, has subscription UI and is on iOS (Android joins when its Superwall key
ships). Play-billed Android, paid readers, former subscribers and App Review builds are never
enrolled. Exposure: `$feature_flag_called` with `$feature_flag = onboarding-superwall-paywall`.

**Mutual exclusion.** The decline-moment paywall test refuses every account this rule reserves,
in either arm (`utils.omi_flags.in_superwall_paywall_layer`). The rollout percentage is the share of
accounts reserved for this test; the decline test runs on the rest.

**Superwall setup (app 58032).** Campaign 124046: placement `omi_onboarding_paywall` shows paywall
303754 (the Superwall design above) to 100% of the arm. Campaign 124047: placement
`omi_checkout_abandoned` shows paywall 303755 (today's monthly offer sheet). Prices reach both as
placement params (`params.omi_*`) from our catalog. Closing the decline sheet keeps the reader on
the onboarding paywall. Both placements are disabled until Nik approves the
side-by-side picture; they are enabled before the rule's rollout goes above 0%.

**Superwall's own experiments (superwall arm only).** Not running yet: each challenger goes to Nik
as a rendered picture first. Prices and trial terms are only today's: a
7-day free trial, today's monthly and yearly prices. Each runs on half of the arm's traffic
(two campaign audiences split on the user attribute `omi_sw_bucket`, 0 or 1, stable per account), read in PostHog by `Superwall Paywall
Shown`/`Action` `experiment_id`/`variant_id`. Directional only (about 30 per variant per day).
1. Templates: the arm's paywall vs a Superwall template with social proof (App Store rating, short
   reviews, trial timeline).
2. Editor and agent without a release: the arm's paywall vs a version Superwall's agent proposes
   (copy, order, plan preselection), published from the dashboard during the test.

**Volume (PostHog, 14 days to 2026-12-09).** About 270 onboarding paywall viewers a day; 28.6% start
a trial within 24 h (iOS 34%, Android 21%). Trial to paid, Stripe, Nov 8-30 organic trials: yearly
50%, monthly 64%. With iOS-only eligibility and a 100% rollout, about 100 to 125 readers per arm a day.

**Primary metric.** Revenue per exposed reader = trial starts × trial-to-paid × first charge
(`Upgrade Succeeded`, then `Billing Subscription Started` from the Stripe webhook).

**What can be read when.**
- Day 7: paywall view → trial start only (about 700 to 875 per arm). At 80% power and two-sided
  α = 0.05 the detectable gap is about 6 pp on a 28.6% base (about 21% relative). Revenue per
  reader on day 7 is an estimate that applies the Nov trial-to-paid rates by plan.
- Day 14: real trial → paid for the readers enrolled in week 1, whose 7-day trials have ended.
  This is the decision read. A lift smaller than about 20% needs a third week.

**Decision rule.** Move the onboarding paywall to Superwall only if, on the day-14 read:
1. revenue per exposed reader in `superwall` is at least 10% above control (point estimate), and
2. the one-sided 95% lower bound of that lift is above +1% (Superwall's fee on paywall revenue), and
3. no guardrail fails.
Otherwise keep today's paywall. A day-7 view → trial result can stop the test early only for harm:
`superwall` trial starts below control with the two-sided 95% interval entirely below zero.

**Guardrails.** Zero double subscriptions and zero Pro-grant failures for `superwall` buyers
(Stripe vs Firestore reconciliation by uid); refund rate not higher than control; trial → paid not
lower by more than 5 pp; `Superwall Paywall Fallback` under 5% of the arm's exposures.

**Kill switch.** Set the rule inactive. The next onboarding paywall is today's; nothing is stored.

**Owner.** Goal: Conversion (Nik). Created 2026-12-09. Review by 2026-12-31.
