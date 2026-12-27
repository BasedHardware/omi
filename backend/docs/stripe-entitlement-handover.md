# Stripe subscription handover

The subscription webhook requires two independent selections. The existing
`ops_kill_switches/stripe_binding_guard` protects the stored subscription.
Only owners also selected by `ops_kill_switches/stripe_entitlement_handover`
use the handover path. Both reads use the billing rollout parser, including
the QA digest list, percentage and disable override. A missing, invalid,
disabled or unreadable second rule keeps the existing guard behavior.
This change creates neither document. Schedule callbacks require the
separate protection in #30097 before rollout.

When another customer renews while the owner still has a paid Stripe term,
the webhook checks the subscription directly. It saves only the two
subscription and customer ID pairs and the signed event timestamp in
`users/{uid}.stripe_handover_candidate`. A newer candidate replaces the
previous one. This field grants no access. A late edit to the current term
leaves it intact.

When that term ends, list active subscriptions on the stored customer,
then on the customer learned from the verified renewal. This also works
when the second subscription ID changes. If neither list reveals a live
plan, check the remembered ID directly, then search by owner.
The live subscription must match the ID, customer and owner metadata,
have no marketplace app ID, and be active on a recognized paid plan with
a period that has started and has time left. The same checks apply to a
different customer's renewal arriving after the old term expires.
The transaction checks the previous subscription, customer, candidate and
account deletion marker before switching the plan and customer together.
A committed terminal decision clears the candidate. Existing checkout
and app-open logic ignore the field.

With no verified replacement, an incomplete customer check, failed provider
lookup or conflicting write returns HTTP 503. The webhook leaves the existing
term intact. An expired term confers no access during a retry. Only after
successful customer checks and the five-minute Search settling window can
an empty result lead to Basic. A renewal on an unknown customer invisible
to Search can still require a later verified event. The existing event
ledger suppresses acknowledged duplicates when enabled.

Look for `stripe_handover` log results `remembered`, `rejected`, `retry`
and `adopted`. The binding guard's retry counters include unavailable
lookups and changed snapshots. Disabling the additional rule stops further
use of the candidate. It does not reverse completed writes.
