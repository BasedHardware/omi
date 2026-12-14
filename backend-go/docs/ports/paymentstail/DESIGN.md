# paymentstail — D5 isolated HTTP unit

The unit has no command registration, production providers, SDK initialization,
SQL, migrations or rollout configuration. Tests mount it only on the apix test
server. No request should be routed here in production.

## Route audit

Source snapshot `a9406ce70c`. Paths below are decorator locations under
`backend/routers/`. The inventory includes hidden service endpoints and
the separate sweep router. Python AST inspection of the nine modules found
45 method and path pairs. Six match the seven GETs declared by
`internal/api/payments/unit.go:117-123`. The seventh is outside the nine.
TestInventory checks the actual Go declarations for duplicates and accounts
for the 39 remaining pairs. Matching a path with another verb is intentional.

| Existing GET | Source |
| --- | --- |
| `/v1/payments/available-plans` | payment.py:607 |
| `/v1/payments/overage-info` | payment.py:879 |
| `/v1/payments/yearly-switch` | yearly_switch.py:40 |
| `/v1/payments/new-owner-offer` | new_owner_offer.py:58 |
| `/v1/payments/retention-offer` | retention_offer.py:39 |
| `/v1/users/me/referral` | referrals.py:50 |
| `/r/{code}` | referrals.py:60 |

| Method | Tail path | Python | Authority |
| --- | --- | --- | --- |
| POST | `/v1/payments/checkout-session` | payment.py:943 | User |
| POST | `/v1/payments/upgrade-subscription` | payment.py:1170 | User |
| DELETE | `/v1/payments/subscription` | payment.py:1467 | User |
| POST | `/v1/stripe/webhook` | payment.py:1783 | Signed |
| POST | `/v1/stripe/connect/webhook` | payment.py:2510 | Signed |
| POST | `/v1/stripe/connect-accounts` | payment.py:2533 | User |
| GET | `/v1/stripe/supported-countries` | payment.py:2565 | Public |
| GET | `/v1/stripe/onboarded` | payment.py:2570 | User |
| POST | `/v1/stripe/refresh/{account_id}` | payment.py:2588 | User |
| GET | `/v1/stripe/return/{account_id}` | payment.py:2608 | Public |
| POST | `/v1/paypal/payment-details` | payment.py:2670 | User |
| GET | `/v1/paypal/payment-details` | payment.py:2693 | User |
| GET | `/v1/payments/success` | payment.py:2705 | Public |
| GET | `/v1/payments/cancel` | payment.py:2719 | Public |
| POST | `/v1/payments/customer-portal` | payment.py:2742 | User |
| GET | `/v1/payments/portal-return` | payment.py:2796 | Public |
| GET | `/v1/payment-methods/status` | payment.py:2809 | User |
| POST | `/v1/payment-methods/default` | payment.py:2826 | User |
| GET | `/v1/apps/{app_id}/subscription` | payment.py:2838 | User |
| DELETE | `/v1/apps/{app_id}/subscription` | payment.py:2902 | User |
| POST | `/v1/users/me/referral/claim` | referrals.py:89 | User |
| GET | `/v2/users/me/referral/campaign` | referrals.py:157 | User |
| POST | `/v2/users/me/referral/campaign/claim` | referrals.py:178 | User |
| POST | `/v2/users/me/referral/campaign/attribution` | referrals.py:193 | User |
| POST | `/v2/referrals/shopify/webhook` | referrals.py:216 | Signed |
| POST | `/v1/payments/retention-offer` | retention_offer.py:46 | User |
| GET | `/v1/payments/cancel-flow-offer` | retention_offer.py:102 | User |
| POST | `/v1/payments/cancel-flow-offer` | retention_offer.py:118 | User |
| POST | `/v1/payments/new-owner-offer/start` | new_owner_offer.py:70 | User |
| POST | `/v1/payments/paywall-decline-offer` | new_owner_offer.py:104 | User |
| POST | `/v1/payments/new-owner-offer/last-call-sweep` | new_owner_offer.py:154 | OIDC |
| POST | `/v1/payments/payment-issue/monthly-switch` | monthly_switch.py:75 | User |
| POST | `/v1/payments/redeem-code` | redeem_code.py:35 | User |
| POST | `/v1/payments/prepaid-code/redeem` | redeem_code.py:56 | User |
| GET | `/v2/payments/plans` | storefront.py:124 | User |
| POST | `/v1/payments/play/purchases` | play_billing.py:47 | User |
| POST | `/v2/internal/play-billing/rtdn` | play_billing.py:80 | OIDC |
| POST | `/v2/internal/play-billing/reconcile` | play_billing.py:97 | OIDC |
| POST | `/v1/payments/onboarding-paywall-tests` | paywall_tests.py:27 | User |

## Implicit state

* A user call derives its owner from apix. The storefront accepts Firebase
  only. Other user routes also accept admin UID authentication. Rate policies
  match the manifest. Availability of a rate counter never grants a lease.
  The rollout resolver supplies trusted build eligibility, account age,
  campaign readiness, checkout currency and enrolled experiment arms.
  The beta channel alone enables read-only preview.
* Firestore `users/{uid}` supplies subscription, billing history, Connect,
  payout, referral and paywall state. User updates and receipts run in
  docstore.Fenced. A marker can stop a write after shell admission.
  PayPal normalization and default selection follow payment.py:2670-2703
  and backend/database/users.py:1868-1898. Account IDs in public landing URLs
  are never looked up or reflected.
* Trial claims recheck paid status and prior claims in the grant transaction
  (backend/utils/referrals.py:116). The 30-day grant cannot be stacked.
  Campaign months and trusted checkout binding are a separate authority
  (backend/utils/referral_campaign.py:186). A disabled claim reads only.
* New owner windows use `new_owner_offers/{uid}`, a seven-day absolute expiry,
  USD minor units and the configured yearly price. Opening never extends an
  existing record. The opening transaction rechecks billing history. Enrollment
  preserves existing arms and assign=false never writes. See
  backend/utils/new_owner_offer.py:128, new_owner_offer.py:152 and new_owner_offer.py:219 and
  backend/utils/onboarding_paywall_tests.py:120.
* No provider effects occur inside a retried Firestore callback. Price IDs
  are restricted to an injected allowlist. The provider must authoritatively
  validate plan, ownership, currency, final amount, quote time, promotion,
  trial, Play and prepaid exclusions before charging. The Play guard also
  runs in the request path. The app cancellation handler deduplicates IDs,
  checks metadata, and refuses partial confirmation (payment.py:2902).
  Retention never overwrites a later webhook renewal state.

## Crash and race table

The D5 retry ledger uses a length-framed SHA-256 operation digest under
`users/{uid}/paymentstail_receipts/{digest}`. A two-minute random-token
lease serializes attempts. Successful JSON receipts contain response data,
never raw webhook payloads, redirect URLs, codes or purchase tokens.
A failed attempt clears the lease without a success receipt.

| Operation and crash point | Durable state and recovery |
| --- | --- |
| Before reservation or during Firestore retry | No provider call. Only a committed lease holder proceeds. |
| During provider call or after success before Finish | Retry after lease expiry with the same operation key. Provider must recover the earlier outcome. A lease alone cannot guarantee one charge. |
| Old holder finishes after takeover | Token comparison rejects the stale writer. A completed result replays without another provider call. |
| Upgrade, cancel, retention, cancel-flow | Subscription and period identify the operation. Cancellation also binds the matching Stripe renewal revision, which changes on reactivation. Upgrades also bind target price and immediate mode. Acceptance re-evaluates terms at the provider (backend/utils/retention_offer.py:144 and cancel_flow_offer.py:382). |
| Declined annual renewal to monthly | Redis SET NX on the per-owner Python lock plus durable subscription-period identity. Refuse on outage, release only the matching token. Provider must confirm the monthly charge before voiding the annual invoice (backend/utils/monthly_switch.py:308). |
| Promo or prepaid redemption | Normalized code scoped to owner and, for promo, subscription. The provider must additionally enforce global promotion-ID uniqueness, resume same-owner grants and reject other owners (backend/utils/promotion_redemption.py:125 and prepaid_code_redemption.py:271). |
| Checkout, portal, refresh | Ephemeral links use call.Operation with the client idempotency key. A new request without that header can create a fresh link. Initial Connect creation uses a stable owner key. App cancellation uses owner, app and subscription. |
| Claim and attribution | One Firestore referral grant. The campaign authority must atomically consume unlocked milestones and bind one checkout per buyer. |
| Last call | OIDC sweep scans projected expiries, rechecks the recipient fence and plan, marks paid readers redeemed and marks a due window sent before dispatch. A crash after the mark can lose a reminder. A retry cannot duplicate it. |
| Play purchase | Token digest is independent of the caller. The provider must verify token/product, bind to one owner, acknowledge and re-read changing payment status. Pending is never cached as final. |
| Webhook or scheduler redelivery | Signed events replay a durable receipt per provider namespace and verified event ID. RTDN takes a token-checked Redis lease and caches completed outcomes for seven days in Redis. Timeouts, rate limits and server errors release the claim for redelivery. Play must deduplicate by notification digest even after eviction. Reconcile re-reads due purchases. |

## Webhook boundaries

Stripe and Connect use distinct verification modes over original bytes and
the shell clock (payment.py:1783 and :2510). Shopify uses the original bytes,
shop, topic and HMAC (referrals.py:216 and backend/utils/referral_checkout.py:213).
Only a verifier may supply the owner and stable event ID. Missing evidence
fails closed. The apix deletion gate runs before the durable claim. Connect
sets a default only on a matching, submitted and enabled account. Shopify
settlement and Stripe reconciliation must confirm completion before ack.

OIDC belongs to the shell. A future host must isolate audience and invoker
for RTDN, reconcile and sweep. Pub/Sub data must decode as a JSON object.
Permanent Play outcomes are acknowledged and transient failures return 503
(backend/utils/play_billing.py:531, play_billing.py:673 and play_billing.py:696).

## Dark boundary and remaining integration work

Tests inject local providers. They exercise HTTP, storage and retry behavior,
not real signatures or live provider reconciliation. Stripe event projection,
invoice and schedule recovery, content unlocking, provider-wide coupon claims,
Play entitlement writes, campaign settlement, storefront pricing/localization,
flag resolution and push delivery remain explicit port obligations. The
Python Stripe dispatcher starts at payment.py:1933. No analytics, cache
invalidation, background jobs or production billing clients are wired.
Do not promote this unit without implementing and verifying those contracts,
including event-to-owner resolution, operation recovery, account deletion
coverage for the receipt collection, route-specific OIDC and parity testing.
