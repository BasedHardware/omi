# Pre-registration: automatic move to monthly after a yearly charge keeps failing (`yearly-decline-step-down`)

**Status: built, not enabled.** The Omi flag store rule is absent, so nobody is enrolled and nothing changes.
Nik, 2026-12-12: "make it switch to monthly automatically if we cannot charge the year". No sentence is added
to Checkout; the advance notice below is the only disclosure. Before any rollout the live Stripe webhook
endpoint must also send `invoice.payment_failed` (it does not today); without that event nothing moves.

**Question.** When a yearly charge keeps failing, does an advance notice followed by one automatic charge of
the same plan's monthly price bring in more revenue per account than today's retries alone, without more
disputes, refunds or churn?

**Why.** Live Stripe, yearly USD cycle invoices 21 to 37 days old: 318 invoices, 93 failed the first attempt,
31 of them paid later, 62 never paid. 87 of the 93 were the first charge after a free trial. First decline:
insufficient_funds 58, do_not_honor 10, card_velocity_exceeded 4 (soft, 72 of 93). Stripe attempts nine times
in 14 days (about days 0, 2.3, 3.9, 6, 8, 10, 11.5, 13, 14) and then cancels. In the wider window 51 of 56
late payments landed on attempts 2 to 5. The one-tap switch to monthly exists today only for true renewals
and has never been used by a customer.

**Enrollment.** Omi flag store rule `yearly-decline-step-down`, read only by the backend
(`utils/auto_monthly.py`). The rollout percentage is the share of eligible declined yearly charges enrolled.
The payload must be `{"after_attempt": N}`, N from 2 to 11; there is no default, so a rule without it enrolls
nobody. Optional `"notice_after_attempt": M` (1 to N-1, default N-1). Suggested:
`{"after_attempt": 5, "notice_after_attempt": 3}`, which puts the notice at about day 4 and the move at about
day 8. With the default notice attempt (4, about day 6) the move follows attempt 5 only when that lands a full
48 hours after the notice, otherwise attempt 6 (about day 10).

Eligible, checked before the arm so both arms hold the same accounts: the account's own Stripe subscription is
`past_due` with an open, attempted `subscription_cycle` invoice, a renewal or the first charge after a trial,
on a consumer plan's configured yearly price in USD (Omi Pro US$269.91, Plus US$161.91 and the older Neo
US$199.99; each moves to its own plan's monthly price: US$29.99, US$17.99, US$19.99); one item, charged
automatically, no discount, no schedule, no pause, no scheduled cancel. Out of the test, by what the account
actually did and not by another rule's rollout: a stored non-control arm of `paywall-trial-yearly-only`, a
yearly switch made under a non-control arm of `yearly-switch-price-test`, a `cancel-flow-offer` taken.

**Arms.** Half each by `sha1("yearly-decline-step-down-arm.{uid}")`, independent of the rollout hash, stored
at `users/{uid}.paywall_tests.yearly_decline` on the first eligible decline so it never moves.
- `control`: today's behaviour, unchanged: Stripe's retries, the existing declined-payment push, the Home row
  with Update, and the one-tap switch to monthly for true renewals only.
- `auto_monthly`:
  1. From the first decline the Home row also offers the one-tap switch to monthly for a declined first charge
     after a trial.
  2. After Stripe's attempt M fails for a money, limit or soft bank reason (insufficient_funds,
     card_velocity_exceeded, withdrawal_count_limit_exceeded, do_not_honor, generic_decline, try_again_later)
     and Stripe still plans another attempt: one push, and the Home row says the same. "Your yearly payment of
     US$269.91 did not go through. On or after Dec 20 we will move you to the monthly plan at US$29.99 a month
     so you keep Omi Pro. Update your card to stay yearly, or cancel in Settings > Plan & Usage." Sent between
     08:00 and 22:00 local, otherwise at 10:00; the 48 hours count from the send.
  3. When a later automatic Stripe attempt, number N or above, fails softly again at least 48 hours after a
     device accepted that push, the server charges the monthly price once. Paid: the unpaid yearly invoice is
     voided, the plan is active monthly, and a push and a Home row confirm it: "You are now on the monthly
     plan. US$29.99 was charged today and it renews monthly. Cancel in Settings > Plan & Usage. For a refund,
     write to help@omi.me." Declined: collection of the yearly invoice is put back as it was, Stripe's retries
     go on, and no second automatic charge is ever made for that invoice.

  Never automatically: before attempt N; without an accepted notice (no device, or no usable time zone); after
  a hard decline (expired, lost, stolen, pickup, incorrect number or CVC, invalid account,
  transaction_not_allowed, previously_declined_do_not_retry, Radar block, authentication_required, or any code
  not on the soft list); after the default card changed since the notice; after a cancel was scheduled or the
  invoice was paid; after the customer's own failed try (only Stripe's automatic attempts count); when the
  monthly price or Stripe's preview differs from the amount in the notice; or when Stripe's attempts plus this
  one would exceed 12 for the invoice.

**Money safety.** One automatic charge per invoice: claimed in Redis and stamped on the invoice
(`omi_auto_monthly_attempt`) in the same call that pauses its collection; fixed idempotency key
`omi-auto-monthly-{subscription}-{invoice}`. The per-user switch lock is shared with the one-tap switch, and
everything is read again from Stripe under it. Order of Stripe calls: read subscription and invoice, read the
default card, read the monthly price, preview the change, pause the yearly invoice, `Subscription.modify`
(monthly price, `billing_cycle_anchor=now`, `proration_behavior=none`, `payment_behavior=error_if_incomplete`,
metadata `omi_monthly_switch_from_invoice` and `omi_monthly_switch_auto`), void the yearly invoice. An unclear
answer is checked against Stripe: landed counts as paid, not landed restores collection. An attempt that never
finished is completed or undone by the next failed-payment event after 10 minutes. A void that fails is
retried by the `invoice.paid` webhook, and the invoice stays paused meanwhile.

**Unit and exposure.** One account. Exposure is `$feature_flag_called` with
`$feature_flag = yearly-decline-step-down` and `$feature_flag_response` = the arm, sent by the app when the
Home payment row is shown to an account the server placed in an arm (`payment_issue.auto_monthly.arm`). The
server logs `yearly decline test assigned uid=… arm=…` at assignment for an intent-to-treat read, because the
advance push exists only in `auto_monthly` and can bring more of that arm back to the row.

**Events.** Server, all unsampled by the keep-list: `Subscription Auto Monthly Notice Sent {deferred}`,
`Subscription Auto Monthly Paid {attempt}`, `Subscription Auto Monthly Declined {decline_class}`,
`Subscription Auto Monthly Skipped {reason}` (`no_notice` counts accounts never charged for lack of an accepted
notice). App: the existing payment row and monthly switch events; `Subscription Monthly Move Confirmed` when
the confirmation row is shown.

**Primary metric.** Stripe revenue per exposed account at day 30 after exposure (paid invoices net of refunds),
by `metadata.uid`.

**Guardrails.** Disputes and refunds on moved subscriptions; churn of moved subscriptions at day 30 and 60;
yearly invoices recovered in full (the move must not replace yearly payments that would have arrived:
compare yearly recoveries after attempt N between arms).

**Sample size.** About 5.8 declined yearly charges a day, about 4.5 with a soft first decline; about two thirds
are still unpaid at attempt 5. At 100% that is about 2.9 accounts per arm per day, so 100 per arm takes about
five weeks and reads only a large difference in revenue per account.

**Decision rule.** Keep `auto_monthly` when its day-30 revenue per exposed account beats control with at
least 100 exposed accounts per arm, disputes plus refunds on moves stay at or below 3%, and yearly recoveries
after attempt N are not lower than control's by more than the monthly revenue gained. Nik decides any ship.

**Safety stop.** Automatic: before every automatic charge the server counts refunds and disputes on the newest
200 paid moves (automatic, and one-tap switches by `auto_monthly` accounts). Above 3% with at least two such
charges (one refund never stops the test) it sets the Redis marker `auto_monthly:stopped`, after which nobody
is enrolled, sets the rule inactive, and records a fallback (`feature_flags`, `safety_stop`). Restarting needs
the marker deleted by hand.

**Kill switch.** Set the rule inactive (`backend/scripts/omi_flags.py set yearly-decline-step-down --inactive`).
Nothing is charged from then on and phones show today's row; no app release is needed. Moves already made stay
on Stripe.

**Not covered.** No email (the backend has no sender): an account whose phone accepts no push is never moved.
No in-app refund button: the confirmation names help@omi.me. Local-currency and Google Play subscriptions.
Existing subscribers agreed to the yearly price only and Checkout says nothing about this move; the notice is
the disclosure, and the dispute risk of that is Nik's call.

**Owner.** Subscription. Created 2026-12-12. Review by 2027-01-12.
