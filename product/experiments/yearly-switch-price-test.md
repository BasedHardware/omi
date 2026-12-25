# Pre-registration: monthly to yearly switch at US$199 for the first year (`yearly-switch-price-test`)

**Closed 2026-12-25 by Nik: successful, goes to everyone.** Numbers are in the [ended tests](README.md#ended-tests); the text below is the plan as registered.

**Status: enrolling since 2026-12-13 15:35 UTC**, Omi rule v261 at 100%, PostHog 708396.
Approved by Nik on 2026-12-09 ("давай попробуем да - добавь эксперимент в постхог тоже"): the first
year at US$199 against today's US$269.91, with a control. No other price is approved.

**Question.** For a monthly Omi Pro payer, which switch offer earns more revenue per subscriber over
60 to 90 days: the yearly plan at US$269.91 (today), the first year at US$199 then US$269.91, or no
switch offer at all?

**Why.** Since 2026-12-08 `mobile-yearly-switch-prompt` shows the switch on Home and in Settings to
everyone, with no control. At full price 258 payers saw the Plans & Billing row in 30 days and 2
switched. A monthly payer is worth about US$129 (US$29.99, 23.3% monthly churn); a yearly payer about
US$509 (47% renewal, an assumption from the older US$199.99 cohort).

**Audience (Stripe, live, read-only, 2026-12-09).** 1,341 active subscriptions on the Omi Pro monthly
price; 1,097 can switch today (128 carry a discount, 111 have a cancellation scheduled, 5 a schedule).
Paid tenure of the 1,097: under 1 month 603, 1-2 months 247, 2-3 months 99, 3-6 months 139, over 6
months 9.

**Enrollment.** Omi flag store rule `yearly-switch-price-test`, read only by the backend
(`utils/yearly_switch_price_test.py`) at `GET /v1/payments/yearly-switch` and at
`POST /v1/payments/upgrade-subscription` with `switch_now`. The rollout percentage is the share of
monthly payers enrolled; a payload `{"exclusive_with": ["<rule>", ...]}` leaves out anyone another
listed rule enrolls (for example the cancel-flow test). Only a reader the switch offer already
qualifies (active, renewing, undiscounted USD Omi Pro monthly on Stripe, not a Google Play build) is
reported in an arm, so the three arms see the same readers.

**Arms.** Equal thirds by `sha1("yearly-switch-price-test-arm.{uid}")`, independent of the rollout
hash, so a rollout change never moves a reader. Each arm applies to all three entry points at once
(Home row, Settings row, Plans & Billing row) and the confirm sheet.
- `control` (A): today's offer, Omi Pro yearly at US$269.91. Named `control` so the PostHog
  experiment (draft 708396) has its baseline.
- `first_year_199` (B): headline "Yearly: US$16.58/mo for the first year" (per month, Nik 2026-12-09),
  then "Billed yearly: US$199.00 for the first year, then US$269.91 a year"; the confirm sheet adds
  "First year: US$16.58/mo, US$199.00 billed yearly" and "Renews <date> at US$269.91". The switch applies live Stripe
  coupon `omi-yearly-switch-first-year-199` (US$70.91 off once, USD, made for this test so its
  redemptions are told apart from the new-owner offer's) to the switch invoice only. The charge today
  is US$199 minus the credit for the unused month; the renewal is US$269.91. An app without this
  build's first-year copy gets arm A's offer, because it would show "US$199.00 a year" with no word
  about the renewal.
- `holdout` (C): no switch offer on any build: no Home row, no Settings row, no Plans & Billing row,
  and `switch_now` is refused. The plan picker in Plans & Billing is unchanged (a yearly change there
  is scheduled for the period end, as before 2026-12-08).

**Money safety.** The server alone decides the arm; the coupon is applied only for a uid this rule
puts in `first_year_199`, after Stripe's coupon is checked to bring the yearly price to exactly
US$199.00 (valid, once, USD, amount off = yearly price minus 19900). The switch is the existing one:
the same subscription is modified (no second subscription), `proration_behavior=always_invoice`,
`payment_behavior=error_if_incomplete` (a declined card changes nothing), the charge must equal the
preview the reader saw at its proration date, and the idempotency key is bound to that preview and
the coupon. Verified in the Stripe sandbox on 2026-12-09 through the backend's own preview and charge code, on
test clocks 3, 10 and 22 days into the month: the sheet's amount equalled the charge each time
(US$171.91, US$179.01, US$191.00 = US$199 minus the unused month's credit), the renewal was the switch
date plus one year, the discount was gone afterwards and the next renewal preview is US$269.91. A yearly to monthly change is scheduled for the period end (no proration credit), so the
discount cannot be turned into credit. Refunds stay with Support; refund the amount actually paid.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = yearly-switch-price-test` and `$feature_flag_response` = the arm, recorded by the app
(this build on) on every offer read that names an arm: Home and Settings read it while
`mobile-yearly-switch-prompt` is on, Plans & Billing whenever it opens, in all three arms alike (the
holdout's read answers `eligible=false, reason=holdout` with its arm). A full-price fallback for a first-year assignment carries no experiment arm on the offer or switch. Older builds record no app exposure.

**Events.** No new events. `Subscription Yearly Switch Shown/Opened/Confirmed/Succeeded/Failed/Dismissed`
carry `$feature/yearly-switch-price-test` after the exposure. Stripe subscription metadata on a switch:
`omi_yearly_switch_arm` and `omi_monthly_paid_days` (paid tenure at the switch).

**Primary metric.** Revenue per exposed monthly subscriber at day 60 and day 90 after exposure:
Stripe paid invoices net of refunds on subscriptions whose `metadata.uid` is the exposed account.

**Secondary / guardrails.** Switch rate per exposed subscriber; monthly cancellations; refunds and
disputes on switch invoices; tenure split of `first_year_199` switchers (from `omi_monthly_paid_days`)
against `control` switchers and against the exposed population, to see long-tenure payers who would
have stayed monthly taking the discount.

**Sample size.** About 366 per arm at 100% from today's 1,097, plus new monthly payers. With a 0.8%
monthly switch rate at full price, 350 per arm detects a switch rate near 4% (80% power, 5%
two-sided); revenue per subscriber at 60-90 days reads only a large difference. Read no earlier than
day 60 for the first enrolled.

**Decision rule.** Keep `first_year_199` for everyone only if its day-90 revenue per exposed
subscriber beats `control` by at least 5% relative and the long-tenure share of its switchers is not
above the exposed population's; keep the prompt (A) only if A beats the holdout. Nik decides any ship.

**Safety stop.** Set the rule inactive if refunds or disputes on switch invoices exceed 3% of
switches, or the coupon is redeemed outside `first_year_199` (Stripe coupon redemptions against
`omi_yearly_switch_arm`).

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py --project based-hardware --database
omi-flags set yearly-switch-price-test --inactive --reason "<why>" --yes`). Every reader gets today's offer at the next read; no app release is needed.

**Owner.** Goal: Conversion. Created 2026-12-09. Review by 2027-03-09.
