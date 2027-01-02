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

## Optional trial offer record

Disabled by default. **Security review is required before enablement.** Confirm server-only
access, review untrusted localized text handling, approve the dispute and legal retention
window, and verify Firestore TTL on `trial_offer_records.expires_at` first. The registry
alone does not activate deletion. The backend requires both `TRIAL_OFFER_RECORDS_ENABLED=true`
and a positive `TRIAL_OFFER_RETENTION_DAYS`. Flutter requires the separate
`OMI_TRIAL_OFFER_RECORDS` build define and a build number. No rollout is configured here.

Schema version 1 records the app's reported text and `device_reported_tap_at` on the
existing trial action. The server computes a separate `copy-` version from the reported
strings, locale, variant and terms. Repeated taps and app builds with identical text and
terms share this version. The record itself retains the app build.
`server_received_at` is when the payment handler received the report.
Neither establishes what a provider rendered or when a purchase occurred. Missing or
malformed reports leave payment unchanged. The shared fallback counter uses
`trial_offer_*` source labels with no identifiers or text.

Stripe receives only the new version, device timestamp and random key on the
subscription. The existing identity and attribution fields remain unchanged. A new
Checkout stages the exact submit message and offer under a digest of its session ID.
A verified expiry removes the pending row. Abandoned rows expire at Stripe's deadline.
A verified completion checks the session, subscription key, customer, price and currency,
then atomically replaces the pending row with the payment record. The next invoice
preview includes hosted discounts and is distinct from an actual charge. A re-delivery
can retry a missed join without changing an already recorded offer.

Google Play captures only Omi's copy on a new purchase and ties retries to that token.
The server checks the verified account, trial phase, plan and timing before recording.
Restores do not supply a tap. The internal store adapter also accepts a verified Apple
transaction key, but this tree has no native App Store subscription verifier, so it
cannot create records from native purchases. The Superwall purchase callback on iOS
opens Stripe. For hosted offers the SDK provides a configuration build and paywall ID,
not the displayed copy. Store these alongside the experiment, assignment (zero means
unknown), tap and requested terms, with a distinct `config-` version. Never infer the
hosted screen's text or any store confirmation from those identifiers.

The payment collection has no account index, UID, customer name, email, raw store token,
or conversation reference. Account erasure leaves only this decoupled payment minimum.
Verified renewal periods can extend expiry to the provider period end plus the approved
window. They cannot recreate a deleted record. Writes and post-response enrichment are
best effort. An outage or process exit can leave a gap. Never backfill a missing tap.
