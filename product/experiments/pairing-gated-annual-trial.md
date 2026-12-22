# Pairing-gated annual trial

**Status: built, not enrolling.** No Omi rule is created by this change. Release owns the pre-live gate.

## Question

Does requiring a successful device pairing before an eligible new annual trial begins improve net retained
cash per assigned account? Keep the plan, annual price, trial duration, consent and 48-hour reminder the same.

## Assignment and treatment

The server assigns eligible new Stripe-capable accounts during the existing onboarding paywall-test read,
before pairing. Eligibility is the existing first-time trial gate: free plan, trial eligible, no Stripe or
Google Play billing history, and not a Play-billing client. A salted account hash assigns 90% to `control`
and 10% to `after_pairing`; the account record is stored at `users/{uid}.paywall_tests.pairing_trial` and
survives retries, devices and rule changes.

- `control`: current annual trial checkout, at the existing `$269.91/year` price.
- `after_pairing`: annual Stripe Checkout is refused until the existing account-level pairing signal records
  a successful device pairing. An absent or unreadable signal cannot start a trial or paid annual billing.
  Pairing again never creates another trial.

Only the 10% arm changes timing. Monthly plans, existing subscriptions and prepaid eligibility keep their
current rules. The separate 48-hour reminder applies equally to both arms.

## Readback

Use equal **51-day maturity from assignment** in both arms. Compare net retained cash per assigned account,
including accounts that never pair, then annual conversion and refunds per billed account. Read aggregate
`assigned`, `paired`, `trial_started`, `billed`, `switched`, `cancelled` and `refunded` counts by arm from the
`Pairing Gated Annual Trial Outcome` event. Events carry only a closed arm and outcome; retries share a stable
insert ID.

There is no launch or assignment-close date yet. Before activation, Release must record the assignment-close
date and the calendar readback date, exactly 51 days later, so the comparison has a fixed maturity window.

## Safety and rollback

Treatment never exceeds 10% of assigned accounts, regardless of the flag's eligible-account rollout share.
No automatic expansion is allowed. Deactivating the rule stops new assignments; accounts already assigned to
`after_pairing` remain pairing-gated. If pairing verification fails, annual trial checkout fails closed before
Stripe Checkout is created. No merge or deployment is implied by this pre-registration.
