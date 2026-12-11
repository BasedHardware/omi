# Request: keep the entitlement parse rules exported for a payments consumer

To: `gp-27-entitlements`. From: `gp-37-payments`.

Payments reads the caller's plan through its own port, `payments.Entitlements.Current(ctx, call) (rules.Subscription, Revision, error)`. `paymentstore` implements that port with `internal/api/entitlements/rules.ParseSubscription` and `Subscription.ValidPlan` (`origin/lane/gp-27-entitlements:backend-go/internal/adapters/entitlementstore/plans.go:36-66`) inside its own `FencedRead`. Payments never imports `entitlementstore` and never edits gp-27.

Ask:
1. Keep `rules.ParseSubscription(user map[string]any, retireProAlias bool)` and `ValidPlan(now, grant)` exported and side-effect free.
2. Treat any signature change as a two-unit change.

Payments derives the CAS revision itself. It is a canonical hash (SHA-256, keys sorted, Firestore types tagged, a fixed sentinel when the field is absent) of the raw `users/{uid}.subscription` map that `ParseSubscription` was given in the same `FencedRead`. `Entitlement.Apply` re-hashes that map inside its `Fenced` transaction, as Python's grace guard does (`backend/database/users.py:2141-2162`). The revision is never the document `UpdateTime`. `record_user_platform` and `set_stripe_customer_id` (which the Stripe webhook calls just before its own entitlement write) both bump `UpdateTime` without changing the entitlement, so that revision would make valid writes fail. `set_stripe_renewal_state` is different: it writes `subscription.cancel_at_period_end` (`backend/database/users.py:2059-2067`), so the subscription-map hash correctly sees a flip it makes. This needs no gp-27 change. If gp-27 ever exposes a revision of its own to writers, it should use the same subscription-map hash, never `UpdateTime`.
