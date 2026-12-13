# Payments Slice 1

The seven GETs from `c14888072596` are available to tests only. No command
mounts the unit. Production routing requires explicit human approval.
Stripe accepts only a disabled origin or an HTTP loopback IP. The invoice
preview POST calculates a quote. No customer or subscription is created.

## Effects on Python main at c3ea45e9fc

Policy follows the serving Python path, including implicit writes. Each
route has `EffectMutation`, so even blanket cache approval cannot admit
the unit through `MountReadOnly`.

| GET | Python behavior under backend/ |
| --- | --- |
| /v1/payments/available-plans | routers/payment.py reads both stored and valid subscriptions with provisioning enabled |
| /v1/payments/overage-info | routers/payment.py calls get_user_subscription with read_only defaulting to false |
| /v1/payments/yearly-switch | routers/yearly_switch.py reads a provisioning subscription before quoting |
| /v1/payments/new-owner-offer | utils/new_owner_offer.py reader_for calls get_user_valid_subscription with provision enabled |
| /v1/payments/retention-offer | routers/retention_offer.py calls get_user_subscription before checking the offer |
| /v1/users/me/referral | routers/referrals.py emits Referral Link Issued |
| /r/{code} | routers/referrals.py sets the referral cookie and emits Referral Link Captured on the legacy path |

In database/users.py the default subscription reader creates missing
subscriptions and migrates legacy free plans. Go normalizes these in
memory and omits Python activity writes. The Go price cache only reads
existing entries. A cache hit cannot change the route classification.

## Storage and eligibility

Account, BYOK and usage reads use `ReadTenant` with relative paths. Two
top-level collections require `FencedRead`. The new-owner window and
account must share one snapshot. The Android cohort is keyed by the
authenticated owner. Both transactions check the deletion marker.

The payments rules package contains the subscription parser and period
and grant logic needed for this slice. The adapter takes rollout rules
through an injected snapshot. Retention requires consistent billing
references and rejects prior customer cancel claims and applied
subscription offers. See [the frozen oracle notes](ORACLE.md) for
remaining differences before any cutover.

## Implicit state

Python also relies on active BYOK enrollment, device activity, cached
prices, rollout membership and the referral cookie. The Go checks use
the injected clock, enrollment fingerprints and a flag snapshot. A
response sets the cookie on the client. The service keeps no redemption
ledger or pending quote. Offer eligibility can change after a response.

## Crash and race table

| Step | Interruption or competing update | Durable result |
| --- | --- | --- |
| Read account and usage | Deletion or a usage write overlaps the read | The fenced snapshot sees one account state. No counters or subscription are saved. |
| Inspect offer | A second request claims an offer after the snapshot | A quote can become stale. No offer is reserved. A future writer must recheck eligibility. |
| Read price or preview invoice | Stub times out or the process exits | A retry may calculate a new quote. No cache fill, charge or invoice persists. |
| Return referral redirect | Connection closes during response | The client may have the cookie. Repeating the link sets it again without creating a claim. |

## Optional webhook authentication

The unbound Stripe verifier consumes raw bytes before JSON decoding. Each endpoint
has its own secret. The Play verifier checks Google's signature, timestamps,
issuer, audience and verified push account using a configured JWKS URL.
Verification has no durable effect. A crash before acknowledgement can lead to
redelivery, so a future handler must deduplicate events before changing access.
