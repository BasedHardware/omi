# Stripe subscription handover

`ops_kill_switches/stripe_entitlement_handover` selects subscription and schedule webhooks
independently of `stripe_binding_guard`. It uses the existing billing rollout
parser for QA digests, percentage and the disable override. A missing,
invalid, disabled or unreadable rule keeps existing webhook behavior. No
configuration is created here. App-open repair and same-ID renewal policy
are unchanged.

## Recognition and handover

A second customer's signed renewal cannot replace a current paid Stripe
term. The webhook records lookup coordinates for each candidate in
`users/{uid}.stripe_handover_candidate`. An unavailable renewal check can
leave a reference with no paid evidence. Only a live, owner-matched
consumer subscription with a recognized paid plan, active status and a
current period qualifies for adoption. A deleted customer or conflicting
customer metadata vetoes the match.

On termination, list active subscriptions for the stored and remembered
customers, including additional pages. Check the original references by
ID if the lists miss them. Search by owner provides additional candidates.
Re-read the live subscription and customer before adoption. An empty Search
can lead to Basic only after the settling window and successful known payer
checks. An unknown customer whose renewal never arrives and remains absent
from Search cannot be discovered this way.

The existing guarded transaction compares the subscription, customer,
candidate state and deletion marker. It switches the customer and plan
together. An unrelated third customer's references survive without any
temporary access evidence.

## Incomplete checks

A failed provider lookup or an unsettled cancellation returns HTTP 503.
A named Cloud Task uses the existing first-report queue and backend origin,
with a distinct OIDC audience for `POST /v2/internal/stripe/handover`.
The payload holds an owner, event reference and fingerprint of the original
term. No webhook body or customer data appears in task names or metrics.
The service must have the existing queue, invoker and Stripe event-read
permissions before activation. A failed enqueue leaves the webhook retryable.

The worker rechecks selection, deletion, binding, the original Stripe event
and the current status of an ending subscription. It runs the same
reconciliation without an app open or another webhook. Further failures
return 503 to the queue. Queue retry limits apply. Disabling the rule stops
new work and queued writes. Completed writes remain.

If a previously verified second subscription cannot be checked by ID,
a temporary hold requires a settled invoice on that subscription and a
matching captured charge. The customer, currency and amount must agree.
A dispute, refund, post-payment credit, missing evidence or a change to
the original plan disqualifies the hold. Only a matching tier or a
verified Pro payment covering Plus qualifies. Preserve the
existing plan and identity through the earlier of that paid period's end
and 24 hours from the first committed hold. Keep the original end,
first hold time, paid boundary and fixed deadline. Neither a retry nor a
later paid-through date can extend the hold. An earlier boundary wins.
A signed cancellation, pause or loss of payment removes that evidence.
A single subscription, an unverified renewal or conflicting ownership
cannot earn a hold. Access
can lapse if no safe evidence is available or the outage exceeds the cap.

## Observability

`omi_stripe_handover_total` uses fixed source and outcome labels.
`omi_stripe_handover_seconds` records latency by source. Both include
decisions before broader rollout and contain no account labels.

Two named tasks observe the same binding at one hour and at expiry.
A shorter paid term gets only the expiry check. They authenticate and
read the stored state without calling Stripe. A transaction marks each
milestone once. A changed binding, recovery, deletion or disabled rule
makes an old check harmless. Either enqueue failure raises an immediate
alarm and returns 503 so redelivery can repair the missing task.

Count committed holds with
`sum(increase(omi_stripe_handover_holds_total{outcome="started"}[24h]))`.
Use the same query with `lost` for a hold that reached its cutoff without
replacement coverage or was downgraded. `overdue` counts unresolved holds
at one hour and `recovered` counts recoveries before the cutoff. These
are operational counters of Stripe coverage changes. They cannot prove
that the app displayed Basic. A process exit after commit and before
scraping can lose a sample.

The Grafana rule in `backend/charts/monitoring/pending/stripe-handover.json`
is a paused template. Resolve `${INFRA_ONLY_RECEIVER}` to the verified
Infra-only contact point during monitoring review. Keep the rule paused
until Infra acknowledges a test delivery. Do not use the general channel.
Validate overdue, lost and enqueue_error before rollout. The rule has no
additional wait. A server or queue outage can delay delivery.

Once a day an independent runner must check hold start and cutoff times
directly in Firestore with read-only access. Alert Infra on unresolved holds
older than an hour, unobserved expirations or a missing successful scan.
Use only aggregate counts. Include the prior day to cover short holds and
a missed run. Verify the runner separately from the API and task queue.

On an alert,
check delivery failures and verify both subscriptions and payment evidence
before restoring access. Do not replay a charge.

## Rollback

Restore the saved rollout document in one conditional write against the
current revision. For a full stop, set `disabled=true` in
`ops_kill_switches/stripe_entitlement_handover`. No redeploy is required.
Check that a fresh webhook uses the legacy path and queued work exits.
In-flight work may finish. A rollback does not unwind completed bindings
or prolong stored holds. Replayed events for the old plan cannot shorten a
committed hold. A matching loss of payment still revokes its evidence.
A saved candidate without a hold does not change the legacy decision.

## Schedule events

A completed or canceled schedule can update only the current Stripe
binding. Re-read that subscription, verify its owner and use the same
replacement check and task if it has ended. A replacement keeps its own
cancellation settings. Ignore late events for the old binding. Owners
outside this rule continue to use the existing schedule handler.
