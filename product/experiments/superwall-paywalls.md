# Pre-registration: Superwall paywalls (`superwall-paywalls`)

First written 2026-12-09 for the onboarding paywall only (key `onboarding-superwall-paywall`, never
given a rule). Rewritten 2026-12-10, before any account is enrolled, for the full integration: one
key, every free-reader paywall. Approved by Nik on 2026-12-09: "control = our current paywall /
onboarding, variant B = the paywall in Superwall; we decide on conversion: if Superwall converts
much better (and pays for its 1%) after a week, we move to Superwall."

**Question.** Does "paywalls served by Superwall, with the experiments its agency runs on them"
earn more per free reader than "our paywalls", by enough to pay for Superwall's 1% fee?

**The one switch.** Omi flag store boolean `superwall-paywalls`. Its rule is a rollout share and
platforms. There is no second split on the phone.
- An account the rule enrolls gets its paywall from Superwall at every `PaywallRouter` opener
  (after sign-up, chat quota, held audio, usage page, settings and the rest), and the Superwall
  SDK is configured for it.
- Every other account gets exactly today's paywalls, and the SDK is never configured for it: no
  Superwall request leaves the phone.
- The comparison is the enrolled share against the rest. The backend can name the group of any
  account (`utils.omi_flags.in_superwall_paywall_layer(uid)`, the same stable hash the rule uses).
- Experiments inside the enrolled share (paywall designs, copy, order) run in Superwall, set up by
  the agency in the dashboard. They are read in Superwall. Prices and trial terms are only
  today's: a 7-day free trial, today's monthly and yearly prices.

**Who can get a Superwall paywall.** A free, trial-eligible reader who buys through Stripe, has
subscription UI, on a platform in the rule. Paid readers, former subscribers (no trial),
Play-billed Android, an unknown billing provider and App Review builds keep today's paywall even
when their account is enrolled. Exposure: `$feature_flag_called` with
`$feature_flag = superwall-paywalls`, recorded when the reader is routed to a Superwall paywall.

**What Superwall shows.** Placement `omi_onboarding_paywall` for the paywall after sign-up,
`omi_paywall` with param `source` for every other opener, `omi_checkout_abandoned` when the reader
leaves the yearly checkout (a campaign may show a decline paywall there; the app asks once per
visit, so a reader who closes it and leaves the checkout again is not shown it twice). The paywalls
are English only: campaigns are limited to the user attribute `omi_locale == "en"`. A reader Superwall has no
paywall for (another language, a holdout, a paused campaign, an error, a paywall that does not
load within 8 s) gets today's paywall for that opener, counted as `Superwall Paywall Fallback`.

**Money.** Superwall never charges. Its buy buttons are Purchase actions on two custom store
products, `omi_pro_yearly` and `omi_pro_monthly`. The SDK hands the purchase to the app, which
opens the shipped Stripe checkout with the catalog price and the 7-day trial, and answers
purchased, cancelled, failed or pending. Unrecognized products fail closed. Restore runs the shipped
restore. Pro is granted and revoked by the same Stripe webhook as today. The prices on the paywall
are user attributes from our catalog (`omi_yearly_price`, `omi_monthly_price`,
`omi_yearly_per_month`, `omi_trial_days`); none is typed into the Superwall editor. The billed
amount stays the most prominent price (App Review 3.1.2).

**Additional custom products on iOS.** The optional `ios_custom_products` map in the
account's existing `superwall-paywalls` payload is empty by default. Key each entry by an
immutable Omi Stripe product identifier, one per placement per account. Bind it to the exact
`placement`, SDK `paywall` identifier, numeric `experiment` and `variant`, catalog `price_id`,
`interval`, `currency` (usd), `amount_minor` and `trial_days`. Never reuse an id for changed terms.
Target only the matching `omi_custom_product_id` placement parameter. Use `omi_custom_interval`
to select the displayed catalog price and `omi_custom_trial_days` for the trial on that screen.
Leave the ordinary paywalls on their existing parameters. A missing match must skip that screen.

The phone refreshes the mapping at purchase and requires the SDK to list that product on
the assigned screen. Existing server price, currency and trial eligibility checks still apply.
The mapping cannot create a price, issue a coupon or authorize an Apple in-app purchase.
Test that the rendered terms and checkout agree on a device before admitting traffic.

**Which checkouts are Superwall's.** Every checkout request says so itself:
`POST /v1/payments/checkout-session` carries `superwall_paywall`, `true` when a Superwall paywall
started it (the purchase controller on iOS, the custom buy actions on Android) and `false` from
every other paywall, sheet and offer. A build older than this field sends nothing. When Superwall
finishes a purchase the app posts its transaction id, and the Stripe Checkout session it opened
when it still holds it, to `POST /v1/payments/superwall-transaction`; the call is fire and forget
and the reader never sees its answer. A card Stripe declines is corrected on Stripe's page: the
app hears nothing until the reader pays or leaves, and leaving is `cancelled`, not `failed`.

**Android.** The Flutter plugin (2.9.0) refuses custom store products in its Android bridge before
the purchase reaches the app. Android paywalls therefore use the custom actions `omi_buy_yearly` /
`omi_buy_monthly`, which open the same checkout. iOS ignores those actions. Its paywalls are
separate copies in the Android app (62018): 303787 (of 303754) and 303788 (of 303755). Android was
run on an emulator (Android 15, Google Play image, Dec 10 2026), not on a phone. Two things differ
from iOS. Superwall's Android SDK (2.10.2) does not build a paywall on a device where Google Play
Billing is unavailable (no Play Store, or no Google account signed in to it): that reader gets
today's paywall. And a custom action is not a purchase to Superwall: for Android it logs
`paywall_open` and `paywall_close` but no `transaction_start` or `transaction_complete`, so Android
conversions are only in our own events and in what the server reports. Keep Android out of the
rule's platforms (`--platforms ios`) until that is accepted.

**Mutual exclusion.** The decline-moment paywall test refuses every account this rule reserves
(`in_superwall_paywall_layer`). The rollout percentage is the share reserved for Superwall; the
decline test runs on the rest.

**Primary metric.** Revenue per exposed free reader = trial starts × trial-to-paid × first charge
(`Upgrade Succeeded`, then `Billing Subscription Started` from the Stripe webhook), enrolled share
against the rest, same eligibility on both sides.

**Volume.** The daily viewer count and the trial and paid base rates are private.

**What can be read when.**
- Day 7: paywall view → trial start only. The detectable gap is about
  6 pp (80% power, two-sided α = 0.05).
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
Start with `--allow <uid>` and `--rollout 0`.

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
