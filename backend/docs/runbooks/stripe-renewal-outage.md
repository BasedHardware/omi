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
cannot start a new allowance. An app request with less than three seconds left
defers the probe and cannot create an allowance. Access ends at paid end + 72 hours at the latest. The effective
reader checks the live switch, deletion marker and binding each time. It keeps the same plan,
price and usage counters. If the receipt grants no access, the same app request can still
run the ordinary paid-plan repair. Each optional Firestore step gets at most one second or half
the remaining request time, whichever is shorter. This covers the switch, reads, begin and commit.
Outside a billing GET, an access check also has a one-second limit. Rollback has a separate
250 ms cleanup allowance within any remaining request time, even after a local timeout.
A local timeout leaves the rest of the GET available for repair. Actual exhaustion of the GET time or
document allowance still returns a retryable 503. The Stripe probe uses the original request deadline.
Workers propagate errors and retry while another check owns the
30-second lease. A wake that arrives before its due time is stored may take over an expired
lease once its own time arrives. Early deliveries retry if they enqueue their own task name.
A verified period advance records the usual release of held
audio in the same transaction. A reversal of a pending invoice or charge blocks late enrollment
even if a subscription update has already advanced the stored plan.
No grace date is stored as a billing date or sent to clients.

Only a contiguous renewal verified against the live charge advances the stored period. A signed
invoice arriving during an outage links the new charge and invoice for revocation and returns 503
for retry. A draft or open invoice awaiting its first attempt can preserve an existing allowance
only for the same active subscription, customer, price and contiguous period. It cannot start
access or advance a date. The same applies when Stripe still shows the exact prior active
period with its original paid, undisputed and unrefunded charge. A healthy first check showing a
draft invoice or the old period closes the receipt without starting an outage allowance. A later
outage cannot open that closed receipt. A declined payment, cancellation, refund or dispute ends
provisional access. A delayed negative event may close a receipt after a successful retry. The
ordinary paid plan still uses its real dates and can be restored by the normal refresh path.
If the stop cannot be recorded the webhook returns 503.

At the deadline the effective plan becomes Basic unless another entitlement applies. The last
task does not poll past the cutoff. Reconnection alone does not restore access. A verified payment
delivery or normal subscription refresh can restore a paid renewal. A failed refresh may return an
error while the provider is still unavailable. Cancellation intent closes the receipt before the
Stripe call. A failed charge with only a customer link conservatively vetoes that customer's receipt.
Cancellation and past-due policies operate independently.

## Operations

- The independent data-plane rule is `ops_kill_switches/stripe_renewal_outage`. The existing billing
  evaluator requires `enabled: true`, optional `qa_uid_sha256s` and integer `percent` of 0, 10 or 100.
  `disabled: true` overrides all cohorts. Missing, unreadable or malformed rules deny access.
- Configuring a service to use the queue and handler is part of activation. Once both
  bindings are present, negative deliveries and cancellation requests consult Firestore even
  when the cohort switch is off. Keep both settings unset before the rollout decision.
- All participating services need the same `STRIPE_RENEWAL_TASKS_QUEUE` and
  `STRIPE_RENEWAL_TASKS_HANDLER_URL`. The latter is the HTTPS target and OIDC audience for
  `POST /v2/internal/stripe/renewal`. Use the existing Cloud Tasks project, location and
  `SYNC_TASKS_INVOKER_SA`. Verify webhook delivery of payment failures, subscription changes,
  cancellations, pauses, credits, refunds and disputes before any rollout.
- `stripe_verified_renewals` uses point reads and hashed Stripe references. Account erasure matches the UID field on each record. Receipts and veto lookups carry
  `expires_at` for future retention configuration. Expiration of access is enforced in code.
  Private task bodies carry the owner and subscription IDs. Task names are hashed.
- Enable the seven-day TTL on `stripe_renewal_stops.expires_at` before configuring the worker.
  A reversal with no known owner link stores only the invoice or charge digest as the key and
  an expiry. Enrollment reads those keys in its transaction so an out-of-order or concurrent
  reversal prevents the grant. The seven-day window covers the entire allowance.
- Before activation, verify the delivered invoice shape includes the expected subscription,
  customer, charge, subscription metadata and line fields. Even historical trial dates currently
  exclude a subscription. Count coverage separately before proposing any wider eligibility.
- Monitor `omi_fallback_total` with `from_mode="stripe_renewal"` and the bounded
  `stripe_renewal outcome=unconfirmed_24h` warning. Check task retries and webhook health before
  widening a cohort. Disabling the rule stops provisional access on the next read. Older server
  versions see the real paid dates only. Neither rollback changes a paid period. While the bindings
  remain, negative deliveries can still close known receipts. Remove the bindings for a complete
  rollback. A wake acknowledged while disabled is not replayed on enable. A subscription refresh
  can resume checks while the original window is open.
