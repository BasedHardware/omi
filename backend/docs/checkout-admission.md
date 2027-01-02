# Recurring checkout admission

The shared `POST /v1/payments/checkout-session` route owns admission to fresh
recurring checkout for all clients. Storefront rendering stays read-only; it is
not a prerequisite for safe checkout. Existing paid-plan changes use
`POST /v1/payments/upgrade-subscription`, not a second subscription.

## Authority and flow

The route validates the target price, existing eligibility and any promotion
code, then calls `_try_reactivate_subscription` before creating a Checkout
session. That boundary reads the raw stored subscription ID, not only the
effective entitlement projection: an expired paid record can project to Basic
and lose its Stripe ID. A missing root customer ID must not bypass verification
of a stored recurring-subscription ID.

| Verified state | Checkout decision |
| --- | --- |
| No stored ID and no existing customer-based recovery | Existing new-buyer path |
| One-time organization grant (`pi_...`) | Existing path; never retrieve it as a Subscription |
| `canceled` or `incomplete_expired` | Fresh checkout allowed |
| Retrieve returns `resource_missing` with HTTP 404 | Fresh checkout allowed |
| Active, cancel-scheduled, same plan and interval | Reactivate the existing subscription; no new session |
| Any other nonterminal state, including unknown future statuses | HTTP 409; manage the existing subscription |
| Unavailable/malformed Stripe state or failed reactivation | HTTP 503; retry, never fresh checkout |

The definitive-absence exception applies only to retrieval. A missing-resource
error during reactivation cannot fall through. Blocked requests do not rewrite
entitlements or customer IDs. Logs report failure type, not provider bodies.
Fresh-checkout success and reactivation response shapes remain unchanged.

## Scope and verification checklist

Refs #21869. This protects checkout-first stale-record requests; it does not
repair an affected account, prove a rollout, deduplicate already-created
subscriptions, or serialize concurrent first-time purchases. An account with
neither a stored subscription ID nor a customer ID cannot be resolved by this
boundary. The separate subscription-read reconciliation remains responsible
for entitlement healing.

- [x] Extend the existing shared checkout/reactivation boundary, not storefront reads.
- [x] Exercise the real HTTP route, eligibility and Checkout builder with fake
  persistence and Stripe SDK objects; assert no new billing side effects on refusal.
- [x] Cover legacy paid/Basic records, missing customer ID, new accounts, referral
  access, one-time grants, terminal subscriptions, recovery and reactivation errors.
- [x] Validate on current main alone (no bundled prerequisite PRs): `routers/payment.py`
  passes the pinned type check, and the checkout-first HTTP regressions plus the
  20-file billing selection pass under `test.sh`; local fixture-backed curl checks
  preserve all four admission outcomes.
- [x] Clients tell the two 409s apart: checkout's 409 (existing subscription) shows
  that reason on Flutter, macOS, web and Windows; only the upgrade route's 409 means
  a pending cancellation ("Resubscribe first").
- [x] Flutter selects the localized existing-subscription message by checkout
  status 409, never by the server's English detail. All current ARBs and generated
  delegates are updated through `app/scripts/l10n.py`; both purchase surfaces
  have English, German and Arabic regression coverage.
- [ ] Exercise checkout/refusal, same-plan reactivation and manage-existing
  recovery end-to-end with an approved Stripe sandbox and installed client.
- [ ] Final reviewed commit passes required checks; remain draft until this and
  the preceding runtime gate are complete.
- [ ] Review and merge the separate protection PR after checks pass.
- [ ] Separately authorize deployment and verify the serving backend revision.
- [ ] Verify the affected customer's Stripe/entitlement state before closing #21869.

Regression contract: `backend/tests/unit/test_checkout_first_subscription.py`.
Read-only drift reporting: [billing reconciliation](runbooks/billing-reconciliation.md).

## Checkout before webhook delivery

The data-plane document `ops_kill_switches/stripe_checkout_guard` is read
once at each new subscription checkout. Absent, unreadable or disabled rules
select the existing checkout behavior. There is no checkout rule cache.
Set `disabled: true` to stop new guarded admissions, including QA. Requests
already in progress may finish. No customer links or subscriptions are
reverted.

The rollout requires release-owner approval at each step. With `enabled: true`,
`disabled: false`, and integer `percent: 0`, only the UID digests in the
`qa_uid_sha256s` array qualify. The next steps are a stable `percent: 10`
cohort and `percent: 100`. Do not put raw IDs or links in telemetry.

Existing clients send no presentation ID. A POST following a published
receipt counts as a new presentation, including a transport retry after a
lost HTTP response. It closes the previous open subscription checkout for
that account before issuing a fresh URL with current attribution. Requests
reading the same predecessor use one Stripe key. If a receipt was written
after the handler began, use that attempt too. The latter check relies on
wall-clock synchronisation between the handler and Firestore. A provider timeout after
Stripe created a session but before the server published it can recover that
same attempt. An expiry race requires a fresh lookup. Completed subscriptions
block another checkout. If closure remains unconfirmed, checkout continues
and the risk counter increases. Two forms could then both complete.

Compare the same UTC intervals a week apart. Use full request counts and HTTP
latency for the endpoint before these metrics existed. Do not substitute a
zero baseline for absent data. Compare completed purchases with the billing
ledger for the same cohort and observation age. Stop expansion on a refusal
increase above 0.5 percentage points or a p95 increase above one second.

* `omi_subscription_checkout_total` counts handler outcomes. Count `created`
  and `recovered` separately. Divide `guard_400`, `guard_409` and `refused`
  combined by total attempts for the refusal rate. The `admission` lane
  includes validation and reactivation before cohort selection.
* `histogram_quantile(0.95, sum by (le, lane) (rate(omi_subscription_checkout_seconds_bucket[30m])))`
  measures handler seconds, including pre-checks. Use the same series with
  `offset 7d` once a full week exists. Transport and middleware are excluded.
* `omi_checkout_expiry_unconfirmed_total` counts links whose closure could
  not be verified, including previously issued links that cannot be read.
* `omi_checkout_completion_total` separates positive `paid` from `no_charge`
  webhooks. Use `receipt="ledger"` for deduplicated events. With the event
  ledger off, `receipt="delivery"` includes retries and cannot prove unique
  purchases. These counts exclude renewals and creator-app payments.

### Verified checkout opt-in

This path is off by default. The same fresh document read must select the buyer
under **both** the existing rule and its optional `verified_checkout` map. The
map has its own `enabled`, `disabled`, `qa_uid_sha256s` and `percent` fields,
with the same allowed percentages and a separate cohort salt. Missing, disabled,
malformed or nonmatching inner rules leave the existing lane unchanged.
Disabling the outer rule still selects legacy. Security review and separate
release approval are required before enabling this path.

For this intersection only, the handler checks the linked customer and searches
subscription metadata by owner across all pages, without an age limit. It
retrieves candidates by ID and requires the same customer and owner, a current
billing period, automatic collection, and a positive recurring paid catalog
price. Active, trialing and past-due plans qualify while still renewing.
Creator apps, paused collection, fixed ends, prepaid codes, scheduled cancellations
and terminal plans cannot establish a duplicate. Before resuming a stored or
recovered cancellation on the same plan, check the customer and owner for an
existing renewal. A verified match takes the management path before any
subscription modification. An inconclusive probe emits a signal and preserves
the existing reactivation path. The stored-ID rules above, Play
eligibility, price validation and trial restrictions remain in force.

A completed Checkout also needs a live verified plan. A verified recent plan or
completion uses the existing 400 pending-sync response. Older owner-search matches
use the existing 409 management response. A failed or inconclusive probe permits
checkout and emits `omi_fallback_total` with `to_mode="checkout"` and a fixed
`checkout_*` source. Other candidates are still checked. The guard never links
a discovered subscription, changes entitlements, refunds or cancels a plan.

A repeat request may return the prior receipt or recover an in-flight attempt.
It must belong to the same owner and customer. The full offer digest includes
trial, platform, attribution, currency, promotions, coupon, redirects and display
terms. Stripe must still show an open, unexpired hosted Checkout with matching
line items, currency, promotion setting and applied discounts. Check completions
before choosing a link, fence expiry against the current intent and reread the
chosen link before publishing. A changed offer replaces the prior form.
Use `lane="verified"` on checkout outcomes, latency and completion metrics.

Search is eventually consistent. An outage, an incomplete provider response,
or a payment racing the last read can still allow duplicates. The session list
covers the most recent 100 sessions in one day, in addition to the saved receipt.
This limit does not apply to owner subscription search. Test with fake providers
using `bash test.sh tests/unit/test_checkout*.py` from the backend directory.
