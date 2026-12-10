# Pre-registration: free trial on yearly only (`paywall-trial-yearly-only`)

**Status: built, not enrolling.** No rule exists. Prices, terms and the split are Nik's; the rule is
created only after he approves the screens and the allocation below.

**Question.** If the 7-day free trial comes only with the yearly plan, and monthly is charged at
start, do we earn more paid subscribers and more revenue per paywall viewer than with the trial on
both plans?

**Why.** Trial starts Nov 8 to 30 (Stripe, organic, promo subscriptions excluded): 662 of 1,356
chose monthly. Monthly trials convert at 64% (425/662) and a monthly payer is worth about $129;
yearly trials convert at 50% (347/694) and a yearly payer about $509 (the 47% renewal rate is from
the old $199.99 cohort, an assumption). Break-even is about 30% of today's monthly choosers moving
to yearly. Competitors, stated as strongly as the evidence allows:
- Fieldy (seen live, Dec 2): no trial at all, yearly preselected
  (`~/mobile-ux-agent/runs/2026-12-02/competitors-live/fieldy/log.md`).
- Plaud ties its trial to the annual plan, from Android strings only; not seen live
  (`~/mobile-ux-agent/runs/2026-12-01/competitors/conversion-teardown.md`,
  `~/mobile-ux-agent/runs/2026-12-02/competitors-live/plaud/log.md`).
- Pocket (`.../competitors-live/pocket/log.md`) is not evidence either way for this question.

**Arms** (Omi flag store rule `paywall-trial-yearly-only`; the server splits 50/50 by
`rollout_hash('paywall-trial-yearly-only-arm', uid)`, independent of the rule's own hash):
- `control`: the shipped trial paywall. Both plans carry the 7-day trial.
- `yearly_only`: same page and prices. Yearly keeps the 7-day trial and its timeline. Monthly says
  "No free trial", the timeline is hidden when Monthly is selected, the terms line reads
  "$29.99/month, charged today" and the button says "Subscribe". Checkout sends no `trial_days`.
  The "try monthly free instead" sheet shown when a reader backs out of yearly is skipped in this
  arm, because its offer is the monthly trial this arm removes (Nik can flip this).
  The page headline "Here's how your free trial works." is unchanged in both arms; it is an open
  question for Nik whether it should change when Monthly is selected.

**Enrollment and eligibility.** `POST /v1/payments/onboarding-paywall-tests`
(`backend/routers/paywall_tests.py`, `backend/utils/onboarding_paywall_tests.py`), called by the
app on the consent screen of onboarding and when the onboarding trial paywall opens. An active
rule enrolls a reader once, if all of these hold, and the arm is stored on `users/{uid}`
(`paywall_tests.trial_terms`):
- free plan, never billed by Stripe or Google Play, still trial-eligible;
- the build buys through Stripe (Play-billed Android builds are excluded: Play trials are Play
  offers set per base plan, and the readout needs a Stripe-verifiable cohort; none today, prod
  keeps every Android build on Stripe);
- not reserved by Superwall (`utils.omi_flags.in_superwall_paywall_layer`, either platform; Superwall
  replaces the native paywall) and not enrolled by `paywall-decline-offer` (#27897, whose control arm is the monthly
  7-day trial this test removes). Checked at assignment, and again at checkout: if one of those
  rules enrolls a stored reader later, that rule's terms win and the reader is dropped from the
  readout.

Paywalls outside onboarding read the stored arm and never enroll. Builds without this code never
ask, are never stored and are never refused at checkout.

**Precedence and allocation.** Both tests in this file pair sample the same onboarding traffic and
split independently (different salts). Test 1 steps aside for the two rules above, so its share of
traffic is whatever they leave. Set the `paywall-decline-offer` rollout before Test 1 starts and do
not change it while Test 1 runs, otherwise Test 1's eligible population shifts mid-test.

**Cells with Test 5 (cancel-flow offers, not built).** Its option C offers a yearly-trial canceller
"switch to monthly at $29.99" as a price swap during the trial, which keeps free days on monthly: the
thing `yearly_only` removes. The server refuses that swap for a `yearly_only` account
(`/v1/payments/upgrade-subscription`, trial interval branch), so Test 5 must not show the option to
those accounts (`users/{uid}.paywall_tests.trial_terms.arm`), or its button fails. Report Test 1 by
Test 5 arm as a check.

**Money safety.** `backend/routers/payment.py` refuses `trial_days` (400 `trial_unavailable`) for a
non-yearly price when the account is stored in `yearly_only` and the rule is still active, so a
client cannot grant itself a monthly trial. Switching a running yearly trial to monthly
(`/v1/payments/upgrade-subscription`) is refused the same way. Only a configured yearly price counts as yearly;
anything unknown is refused. The trial checks now run before the cancel-scheduled reactivation
path, so a trial request never reactivates or re-trials an existing subscription. Deactivating the
rule stops the refusal at once (everyone back on today's terms).

**Exposure.** `$feature_flag_called`, `$feature_flag = paywall-trial-yearly-only`, response
`control` or `yearly_only`, sent when the trial paywall shows its offer to an enrolled reader.
Order by event time. An account with both responses is excluded and counted (expected: none).

**Outcome events** (registered in `contracts/analytics`, names match the keep-list, not sampled):
`Paywall Trial Terms Checkout` with `arm`, `interval` (`month` | `year`), `trial` and `outcome`
(`purchased` | `cancelled` | `failed`). App events are a cross-check; the decision uses Stripe.

**Primary metrics** (Stripe, subscriptions with `metadata.uid` = exposed account):
- paid subscribers per exposed reader at day 14 after exposure (a monthly without trial pays at
  start; a trial pays at day 7), split by plan;
- revenue per exposed reader, first charge within 14 days, split by plan; projected with the
  payer values above as a secondary view.

**Guardrails** (each per exposed reader and per first $269.91 / $29.99 charge, within 14 days of
the first charge): refunds, disputes, subscriptions ended by Support. Also trial starts per exposed
reader and `Product Error` per reader.

**Sample size.** About 780 exposed per arm detects a 7-point change in trial starts; revenue per
viewer is noisier and likely needs about 1,500 per arm. About 258 accounts a day open the onboarding
paywall for the first time (PostHog `Paywall Opened`, `source = onboarding`, first per person, Nov 26
to Dec 9: iOS 159, Android 97). Play-billed Android is none today (prod `ANDROID_BILLING=stripe`,
empty Play cohort) and the Superwall arm enrolls nobody yet, so nearly all of them are eligible.
At 100% of that traffic: about 6 days for the trial-start read and 12 for the revenue read, plus
14 days of outcome window; less traffic if `paywall-decline-offer` takes its share first.

**Decision rule.** Ship `yearly_only` if revenue per exposed reader is higher and paid subscribers
per exposed reader are not lower by more than 5% relative, with no guardrail worse by more than
20% relative. Read at 1,500 exposed per arm.

**Safety stop.** After 400 exposed per arm, switch the rule off if paid subscribers per exposed
reader in `yearly_only` are lower by more than 25% relative, or refunds plus disputes per first
charge are more than double control's.

**Kill switch / rollback.** Deactivate the rule. The server then answers no arm, checkout stops
refusing, and every build shows the shipped paywall on its next read. No app release needed.

**Owner.** Goal: Conversion. Created 2026-12-09. Review by 2026-12-30.
