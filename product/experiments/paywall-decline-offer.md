# Pre-registration: the offer after a yearly checkout is left (`paywall-decline-offer`)

**Status: built, not enabled.** The Omi flag store rule is absent (nobody enrolled) until Nik has
seen the three sheets and the app build with the arms is live. Approved by Nik on 2026-12-09: test
the long trial and the US$199 first year, both as competitors do. No other price is approved.

**Question.** When a free reader backs out of the yearly trial checkout, which offer earns more
revenue per reader: the monthly 7-day trial, the yearly plan with 30 days free, or the first year
at US$199?

**Why.** Across platforms, about 45 to 55 distinct readers a day reached this moment (PostHog,
Dec 1–9) and about 5 a day bought monthly there. Stripe, organic trials started Nov 8-30 (promotion-code subscriptions excluded):
yearly trial to paid 50% (347/694), cancelled in trial 37%, first charge failed 10%; monthly trial to
paid 64% (425/662), cancelled 29%, failed 6.5%.

**Enrollment.** Omi flag store rule `paywall-decline-offer`, read only by the backend at
`POST /v1/payments/paywall-decline-offer`, which the app calls at the moment itself (after the fresh
subscription read that already gates the monthly sheet). The rollout percentage is the share of
eligible readers enrolled. Eligibility is checked before the arm so all arms see the same readers:
free plan, no Stripe customer, no Google Play history, still trial-eligible, a build that buys through
Stripe (Play-billing builds are left out, because a 30-day Play trial needs a Play offer), a USD
checkout (the coupon is USD only), no new-owner window opened outside this test, and not enrolled by
another paywall experiment: the `superwall-paywalls` rule on the phone that asks (`utils.omi_flags.superwall_reserves`:
its platform limit applies to the request's `X-App-Platform`, so an iOS-only Superwall rule leaves Android
readers here; a request without a platform is reserved on every platform), or any rule named in
the payload `{"exclusive_with": [...]}`. A Google Play build never asks.

**Arms.** Equal thirds by `sha1("paywall-decline-offer-arm.{uid}")`, independent of the rollout hash,
so a rollout change never moves a reader.
- `control`: the shipped "Not ready for a year?" monthly 7-day trial sheet, unchanged.
- `long_trial`: the yearly plan (US$269.91) with a 30-day free trial, on the shipped onboarding
  downsell sheet (`TrialUpsellContent`), through the same Stripe checkout with `trial_days=30`.
- `first_year_199`: the shipped new-owner sheet (`NewOwnerOfferSheet`); the server opens this
  reader's own 7-day window and checkout applies coupon `omi-new-owner-first-year-199` (US$70.91 off
  once) only while it is open. The window's Home row and last-day push follow, as for that offer.

In onboarding, the 30-day downsell after the paywall closes does not follow a `long_trial` or
`first_year_199` sheet (that sheet was the one offer after the decline). `control` keeps it.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = paywall-decline-offer` and `$feature_flag_response` = the arm, sent when the server
answers with an arm the build can show (and for `first_year_199` with a closed window, which was
shown earlier). The server logs `paywall decline offer uid=… arm=… reason=…` for every answer.

**Events.** `Paywall Decline Offer Shown {arm}`, `Paywall Decline Offer Accepted {arm, outcome}`,
`Paywall Decline Offer Dismissed {arm}` (consumer `contracts/analytics/consumers/paywall-decline-offer.json`).
The control arm also keeps the existing `Paywall Monthly Fallback *` events.

**Primary metric.** Revenue per exposed account at day 45 after exposure, provider-confirmed: Stripe
paid invoices (net of refunds) on subscriptions whose `metadata.uid` is the exposed account. Day 45
covers `long_trial`'s first charge on day 30 plus its retries.

**Secondary / guardrails.** Paid share per exposed account at day 45; trial cancels before the first
charge; first-charge failures; refunds within 14 days; `first_year_199` renewals are out of the read.

**Sample size.** Superwall reserves all iOS traffic. In Nov 26–Dec 9, 2026, 159 Android accounts
saw the monthly fallback sheet with a trial. Of 157 with a Firestore user record, none showed
prior billing, Play history, Play-client cohort membership or an outside new-owner window. The
preceding Stripe Checkout was USD for 113 and another currency for 42. Two had no checkout match.
Across paywalls the 113 USD matches estimate 8.1 eligible/day, or 2.7/arm/day at 100%.
Within sessions with an earlier onboarding opener, the 84 matches imply 6.0/day, or 2.0/arm/day. The
[registry](README.md#where-the-numbers-come-from) gives the matching window and historical limits.

Plan for 300–350 per arm. At the unrounded rate, reaching the 300-account decision minimum takes
112 days, followed by 45 days for outcomes. With test 1 on the Dec 15 train and read Jan 30,
a Jan 31 start here would put the end of enrolment at May 23 and the read at Jul 7. If test 1
starts Dec 17 and reads Feb 1, a Feb 2 start here gives May 25 and Jul 9. Both forecasts assume
approval and full eligible traffic. Onboarding traffic alone would take 150 days for the same
300 per arm: a Jan 31 start ends Jun 30 and reads Aug 14 (Jul 2 and Aug 16 for a Feb 2 start).

**Decision rule.** Ship the arm with the highest day-45 revenue per exposed account when it beats
control by at least 10% relative with both arms at 300+ exposed accounts; otherwise keep control.
Nik decides any ship; nothing here changes a price.

**Safety stop.** Set the rule inactive if refunds or disputes on arm purchases exceed 3% of their
purchases, or first-charge failures in `long_trial` exceed twice control's. Open first-year windows
run to their date.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py set paywall-decline-offer
--inactive`). Phones then get no arm and show the shipped monthly sheet; no app release is needed.

**Owner.** Goal: Conversion. Created 2026-12-09. Review by 2027-01-09.
