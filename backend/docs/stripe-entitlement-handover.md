# Stripe subscription handover

`ops_kill_switches/stripe_entitlement_handover` selects subscription webhooks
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
only a confirmed paid invoice can support a temporary hold. Preserve the
existing plan and identity through the earlier of that paid period's end
and one hour from the first hold. The original end and fixed deadline stay
in the candidate state so repeated failures cannot extend the window.
A signed cancellation removes that evidence. A single subscription, an
unverified renewal or conflicting ownership cannot earn a hold. Access
can lapse if no safe evidence is available or the outage exceeds the cap.

## Observability and schedule dependency

`omi_stripe_handover_total` uses fixed source and outcome labels.
`omi_stripe_handover_seconds` records latency by source. Both include
decisions before broader rollout and contain no account labels.

Schedule callbacks are owned by #30097. Before rollout, its schedule fence
must select the union of the binding and handover cohorts. Its original
binding-only check would leave handover-only owners exposed to late schedule
events. This change leaves the schedule implementation separate.
