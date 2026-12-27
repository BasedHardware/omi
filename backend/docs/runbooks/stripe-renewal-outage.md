# Delayed Stripe renewals

Disabled by default. Security review and separate approval are required before rollout. No infrastructure,
queue, TTL policy, subscription changes on Stripe or activation ship here.

The signed paid-invoice handler can record a future check only for an enrolled owner, a single paid
`subscription_cycle` line and the matching live subscription with an expanded, captured, undisputed and
unrefunded charge. Owner metadata, customer, subscription, plan, dates and the local cancellation revision
must agree. Missing fields, older API shapes, new purchases, discounts, trials, grants, prepaid terms and
Play subscriptions do not qualify. There is no scan or backfill.

The worker and subscription GET share a 30-second claim. At lapse, only a failed direct subscription GET
(connection, provider 5xx outage or throttling) permits provisional access. A named follow-up must be
enqueued first. Rechecks run at 2, 10 and 30 minutes, 2 hours and every 6 hours from the paid end. Long
periods use intermediate wakes at most 28 days apart. Late tasks skip missed intervals. A delayed recheck
does not end an existing outage allowance or move its deadline. A late first check alone cannot grant
access. A qualifying Stripe read failure and a queued follow-up are still required to start it.
During a queue timeout the worker returns 503 for retry. A subscription GET can still read a
previously approved allowance with the same deadline and eligibility checks. A failed enqueue
cannot start a new allowance. Access ends at paid end + 72 hours at the latest. The effective
reader checks the live switch, deletion marker and binding each time. It keeps the same plan,
price and usage counters.
No grace date is stored as a billing date or sent to clients.

A confirmed contiguous renewal advances only that same row. A signed paid invoice can confirm payment
during an outage while HTTP 503 preserves the existing Stripe retry and charge verification. Direct negative
results and negative webhooks close the receipt. The next subscription GET can still recover a genuine
paid renewal through normal reconciliation. Cancellation intent closes the receipt before the Stripe call.
A failed charge with only a customer link conservatively vetoes that customer's receipt. Cancellation
and past-due policies operate independently.

## Operations

- The independent data-plane rule is `ops_kill_switches/stripe_renewal_outage`. The existing billing
  evaluator requires `enabled: true`, optional `qa_uid_sha256s` and integer `percent` of 0, 10 or 100.
  `disabled: true` overrides all cohorts. Missing, unreadable or malformed rules deny access.
- All participating services need the same `STRIPE_RENEWAL_TASKS_QUEUE` and
  `STRIPE_RENEWAL_TASKS_HANDLER_URL`. The latter is the HTTPS target and OIDC audience for
  `POST /v2/internal/stripe/renewal`. Use the existing Cloud Tasks project, location and
  `SYNC_TASKS_INVOKER_SA`. Verify webhook delivery of payment failures, subscription changes,
  cancellations, pauses, credits, refunds and disputes before any rollout.
- `stripe_verified_renewals` uses point reads and hashed Stripe references. Account erasure matches the UID field on each record. Receipts and veto lookups carry
  `expires_at` for future retention configuration. Expiration of access is enforced in code.
  Private task bodies carry the owner and subscription IDs. Task names are hashed.
- Monitor `omi_fallback_total` with `from_mode="stripe_renewal"` and the bounded
  `stripe_renewal outcome=unconfirmed_24h` warning. Check task retries and webhook health before
  widening a cohort. Disable the rule to stop serving existing receipts immediately.
