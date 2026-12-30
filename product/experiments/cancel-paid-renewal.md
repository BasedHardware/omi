# Paid renewal offer after Cancel Subscription

[Intent and scope](https://github.com/BasedHardware/omi/issues/31568). Owner is Experiments.
Registered 2026-12-29 for review by 2027-01-28.

Does one discounted renewal increase paid retention without reducing net revenue per eligible account?
Paid Omi Pro subscribers on Stripe in USD can enter for any cancellation reason. Require one ordinary monthly
or annual item, a known Pro price, an active subscription in good standing, no scheduled change or cancellation,
no competing discount or prior redemption, and a verifiable invoice. Prepaid, trial and store subscriptions stay out.

Only clients with the new step call `GET /v1/payments/paid-renewal-offer`. The Omi rule `cancel-paid-renewal`
controls enrollment. A separate stable account hash with the key `cancel-paid-renewal-arm` assigns the first 10%
to `control` and the other 90% to `offer`. Control keeps the existing flow, including the existing stay offer
where eligible. Treatment replaces that offer. Tapping Cancel Subscription on the consequences screen opens one
additional step. Cancel Subscription on that step cancels directly. The retired `cancel-flow-offer` remains off.

The next month costs $1. The next year costs 50% of the actual annual price, with the exact charge taken from
Stripe's preview. The screen states the one-time amount and date, then the regular amount, period
and date before acceptance. There is no charge today. The client sends the quote reference to
`POST /v1/payments/paid-renewal-offer`. The server verifies the subscription and recomputes the terms before
applying a one-use discount without proration. Regular prices and billing anchors do not change. Redemption is
shared with earlier cancellation offers and the monthly stay offer.

An absent or inactive rule or zero rollout stops enrollment and new redemptions. Applied discounts remain in
place. A changed quote prevents acceptance. Cancellation remains available.

Use the first `$feature_flag_called` per eligible account with key `cancel-paid-renewal` for assignment.
Count actual treatment screens separately with Subscription Cancel Offer Shown for `paid_month_1` and
`paid_year_half`. Subscription Cancel Offer Accepted distinguishes applied from failed. Compare renewal invoice
payment per exposed account seven days after the first scheduled renewal, stratified by billing interval.
Track net revenue per exposed account, payment failures, refunds, disputes and cancellation errors.
