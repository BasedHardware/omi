# Pre-registration: cancel-flow offers for trial and yearly cancellers (`cancel-flow-offer`)

**Status: built, not enabled.** The Omi flag store rule is absent (nobody enrolled) until Nik has seen the
final screens and the app build with the test is live. Approved by Nik on 2026-12-09: set C, the offer depends
on the cancel reason; a yearly price is shown per month, with the yearly charge stated right under it. No new
price: US$199 is the first-year price Nik approved for test 4.

**Question.** On the last cancel step, do trial cancellers and paid yearly cancellers keep their plan more
often when they get an offer that answers their reason than with today's screen?

**Why.** Stripe, cancel requests Dec 9 back 14 days, all channels: 685. Trials 430 (yearly trial 288, monthly
trial 142) and paid yearly 89 get no offer today; paid monthly (160) gets the live 50%-off-3-months stay offer
(`utils/retention_offer.py`, 54 redemptions since Oct 25). In-app, 227 of 530 stated reasons were "too
expensive".

**Enrollment.** Omi flag store rule `cancel-flow-offer`, read only by the backend at
`GET /v1/payments/cancel-flow-offer?quoted=true&reason=…`, which the app calls when the last cancel step opens. The
rollout percentage is the share of eligible readers enrolled. The payload must name the tests to stay out of,
`{"exclusive_with": ["<test 1 key>", …]}`; a rule without it enrolls nobody. An account with a stored
test 1 arm (`users/{uid}.paywall_tests.trial_terms.arm`, any value) is never enrolled either; an absent or
malformed field counts as not in test 1. No arm offers a switch to the monthly price. Eligibility is checked before
the arm, so both arms see the same readers: a Stripe Omi Pro subscription in USD that is in its free trial or
is paid yearly; no discount, schedule, pending update, pause or scheduled cancellation; no refunded or
disputed charge on the customer; the customer never took this offer or the 50% stay offer; not prepaid. Paid
monthly subscriptions (the live stay offer) and Google Play subscriptions (cancel in the store) never enter.
A paid yearly subscription whose reason is not "too expensive" is not in the test.

**Arms.** Half each by `sha1("cancel-flow-offer-arm.{uid}")`, independent of the rollout hash.
- `control`: today's last step, unchanged (Keep My Trial or Keep Subscription).
- `offer`, by reason:
  - trial, `too_expensive`: the yearly plan at US$199 for the first year, shown as US$16.58/mo with
    "Billed yearly: US$199 on {trial end}, then US$269.91 a year. Nothing is charged today." A monthly trial
    switches to the yearly price in place (trial kept, no proration); a yearly trial keeps its plan.
  - trial, any other reason: 14 more free trial days (`trial_end` + 14 days, no proration).
  - paid yearly, `too_expensive`: the next year at US$199 (US$16.58/mo), billed on the renewal date.

  The offer button replaces Keep My Trial or Keep Subscription. Both arms still offer Cancel Subscription.
  The day-30 plans-kept comparison measures the combined effect of the reason-specific offer and the
  removal of the standalone Keep action.

  The US$199 is the live coupon `omi-yearly-switch-first-year-199` (US$70.91 off once) on the US$269.91
  yearly price. If the coupon or the yearly price changes, the server stops offering it, so the price shown
  is the price charged.

**Money safety.** Once per Stripe customer, ever, across this test and the stay offer (customer metadata
`omi_cancel_offer_subscription`, idempotent per customer). Writes are serialized per customer (Redis lease)
and carry a fixed per-subscription idempotency key; the subscription is stamped `omi_cancel_offer_applied`.
The app sends the quote ID from the displayed sheet. Acceptance compares it with the live subscription,
cohort, offer, amounts, currency, billing interval and dates before claiming. Stripe stores the matching receipt
with the mutation. A stale sheet or unbound replay returns 409. Older clients receive the ordinary cancellation
screen. The live monthly offer can resume an earlier cancellation only with its displayed renewal revision.
If cancellation overlaps the resume, the ordinary DELETE seals the pending Stripe write before acknowledging.
No write charges now; each change bills at the next invoice. Checked in the Stripe sandbox on 2026-12-09: a
monthly trial switched to yearly stays trialing with a US$0 update invoice and a US$199 next invoice; a yearly
trial's next invoice is US$199; a 14-day extension moves `trial_end` by 1,209,600 s with no invoice; a paid
yearly subscription's renewal invoice is US$199 and no new invoice is created.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = cancel-flow-offer` and `$feature_flag_response` = the arm, sent when the server answers with
an arm the build can show. The app deduplicates this event per identity and arm. The server logs
`cancel flow offer uid=… arm=… reason=…` for every answer.

**Events.** `Subscription Cancel Offer Shown {arm, offer, reason}` and
`Subscription Cancel Offer Accepted {offer, outcome}` (consumer
`contracts/analytics/consumers/cancel-flow-offer.json`); both pass the keep-list unsampled. Shown counts one impression
each time the last step loads a displayable arm, including repeat visits. For account-level acceptance, divide
distinct offer-arm accounts with an Accepted event whose outcome is `applied` by distinct exposed offer-arm
accounts. The existing cancel-flow events (`Subscription Cancel Confirmed`, `Kept Plan`, `Abandoned`) carry
the outcome in both arms.

**Primary metric.** Plans kept at day 30 after exposure per exposed account, from Stripe by `metadata.uid`:
the subscription is not cancelled and not scheduled to cancel, for trials after a paid first invoice.
Read separately for three groups: trial too expensive, trial other reasons, paid yearly too expensive.

**Secondary / guardrails.** Revenue at day 60 per exposed account (paid invoices net of refunds); refunds and
disputes on accepted offers; first-charge failures after an extension.

**Sample size.** About 21 eligible cancel flows a day (registry, Nov 25 to Dec 9), most of them trials. Trial
groups reach about 300 per arm in roughly 4 weeks at 100%; paid yearly too expensive is small (about 45 paid
yearly cancels a week, of which a share say too expensive) and reads only large effects.

**Decision rule.** Ship an offer for a group when its day-30 plans kept beats control by at least 10 points
with both arms at 300+ exposed accounts and day-60 revenue per exposed account is not lower; otherwise keep
control. Nik decides any ship.

**Safety stop.** Set the rule inactive if refunds or disputes on accepted offers exceed 3% of acceptances, or
first-charge failures after an extension exceed twice control's.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py set cancel-flow-offer --inactive`).
Phones then get no arm and show today's screen; no app release is needed. Applied offers stay on Stripe.

**Not covered.** Paid yearly cancellers with another reason (no free-time path without turning the plan into a
trial). The trial-ending reminder push skips discounted trials (`utils/trial_reminder.py`), so a trial that
takes the US$199 offer gets no reminder push; the screen states the charge date and amount.

**Owner.** Subscription. Created 2026-12-09. Review by 2027-01-09.
