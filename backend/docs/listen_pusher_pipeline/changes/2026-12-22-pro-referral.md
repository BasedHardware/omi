# Pro referral qualification

With exactly two dedicated UIDs in `PRO_REFERRAL_QA_UIDS` on the API and Python
finalizers, a durable classic or v3 conversation-created delivery can record
the friend's first completed speech. Manual integration requests, discarded,
locked, historical, hidden and non-speech rows do not qualify. Only a timestamp
is retained. No audio is fetched. Off by default.

The account transaction serializes the receipt with a link claim in either
order. One friend earns at most one inviter credit, including across delivery
retries. Subscription refresh redeems banked time after commercial access ends.
See [synthetic coverage](../../../tests/unit/test_referrals.py).

A failed receipt write propagates to the existing bounded finalizer retries.
Device session, capture and calendar metadata are allowed. Go ordinary-sync
finalization (including folded sync and inline Notes fanout) and native batch
summary commits do not run this Python hook. A handback counts only when the
Python finalizer subsequently delivers a qualifying creation event. Keep QA on
the Python path. Activation writes the same Go paid-release intent as Shopify.

Stripe-linked Basic rows need a matching terminal snapshot on subscription
refresh. For an undated paid plan, check `referral_credit.needs_period_repair`
on the QA account. Reconcile the missing term via the existing provider writer
and refresh the subscription. Never guess a period end or manually start the
promo clock. A valid paid term continues to take priority until it ends.
