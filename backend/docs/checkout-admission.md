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

## One plan at a time

A card checkout, a prepaid code and a free month (tapped or automatic) hold the same
account lock (`subscription_mutation.claim_lock`) around a fresh check and the write.
Without Redis none of them starts: try again.

`prepaid_trial.require_settled` retrieves every remembered checkout by its ID, newest
first, and for a linked customer lists the open ones. It never closes one.

| Found | Code or free month | Card checkout |
| --- | --- | --- |
| Paid, plan live or in trial | `has_plan` | 400 |
| Open | `try_again` | Goes on: it replaces the open one |
| Payment not finished, unknown, or no answer from Stripe | `try_again` | 503 |
| Expired, plan ended, or unknown to Stripe | Goes on | Goes on |

An open checkout can be paid for 24 hours, so a code can wait that long. What a linked
customer already bought is read from that customer's subscriptions. A marketplace
app's subscription does not count. A free trial may stand next to a code or a free
month only with the overlap switch on, and only while Stripe still shows that trial
right before the write. A live Shopify month is a plan for a code and for a card
checkout; other grants still let their owner buy.

## Checkout before webhook delivery

The data-plane document `ops_kill_switches/stripe_checkout_guard` is read
once at each new subscription checkout. Absent, unreadable or disabled rules
select the existing checkout behavior. Either way a first checkout's session
ID is listed for the app-open repair below, or the link is not handed out. There is no checkout rule cache.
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

## First purchase without its webhook

`utils/checkout_repair.py` runs on the subscription read of an account with no
linked Stripe customer. It retrieves the sessions listed in
`users/{uid}.stripe_open_checkouts`, newest first, and stores the plan through
the same fenced write the webhook uses, with the same first-week payment facts.
It only reads Stripe.

| Session | Next lookup |
| --- | --- |
| None listed | Never |
| Open, or Stripe could not answer | At most one a minute |
| Completed and paid, plan running | None: the customer is linked |
| Expired, or its purchase was canceled, refunded in full or disputed | Never: it leaves the list |
| Completed but not grantable (owner, price, declined charge) | One a day |

The list holds five sessions. A sixth checkout first closes the oldest link at
Stripe. If that link was paid, the checkout is refused as already subscribed.
If Stripe cannot confirm, the new link is refused with a 409.

Each lookup is one Stripe call; a second follows only if the account changed
between the read and the write. An open session lives 24 hours, so one link
causes at most 1,440 calls, by opening the app every minute for a day, and five
links at most 7,200.

Every app-open repair (this one, the stored subscription, the linked customer
and the daily search) reads the latest payment with its last Stripe call before
the write. A full refund or a dispute never gives access.
