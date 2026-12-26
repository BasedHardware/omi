# Pre-registration: a longer trial for trial cancellers (`cancel-trial-extension`)

**Status.** Built and off. There is no rule in the Omi flag store. A longer free trial is a condition of sale, so it
starts only on Nik's own yes. Asked for by Omi's experiments consultant on 2026-12-25, who approved the screens.

**Question.** Do trial cancellers become paying subscribers more often when the cancel flow offers a longer trial?

**Audience.** Omi Pro trials on Stripe in USD, 7 or 30 days long, whatever cancel reason was chosen. The other
eligibility rules are those of [`cancel-flow-offer`](cancel-flow-offer.md): no discount, schedule, pause or scheduled
cancellation, no refunded or disputed charge, and neither that offer nor the 50% stay offer ever taken. Google Play
subscriptions cancel in the store and never enter.

**Arms.** By `sha1("cancel-trial-extension-arm.{uid}")`, independent of the rollout hash.
- `control`, 10%: today's flow. Cancel Subscription cancels.
- `offer`, 90%: Cancel Subscription opens one more screen. A 7-day trial becomes 30 days and a 30-day trial becomes
  45, both counted from the trial's start. The full price and the date it is charged stand above the button, and
  Cancel Subscription stays under it.

**Exposure.** `$feature_flag_called` with `$feature_flag = cancel-trial-extension` when the last cancel step gets its
answer, the same moment in both arms. The server names the arms `extend_offer` and `extend_control`, so a build
without the screen shows and records nothing.

**Money.** The only write moves `trial_end` with no proration, so nothing is charged and the plan and price stay.
It leaves `cancel_at_period_end` alone. Once per Stripe customer, ever, with the claim, lease and idempotency keys of
`cancel-flow-offer`. Stripe sends `trial_will_end` again for the new date, which sends the reminder push.

**Primary metric.** A paid first invoice per exposed account, from Stripe by `metadata.uid`, 45 days after exposure.

**Guardrails.** Refunds and disputes on accepted offers; first-charge failures; AI cost of the added trial days.

**Kill switch.** Set the rule inactive. Trials already extended keep their new end date.

**Owner.** Goal: Churn. Created 2026-12-25. Review by 2027-01-25.
