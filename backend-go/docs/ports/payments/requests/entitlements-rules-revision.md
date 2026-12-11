# Request: keep the entitlement parse rules exported for a payments consumer

To: `gp-27-entitlements`. From: `gp-37-payments`.

Payments reads the caller's plan through its own port, `payments.Entitlements.Current(ctx, call) (rules.Subscription, Revision, error)`. `paymentstore` implements that port with `internal/api/entitlements/rules.ParseSubscription` and `Subscription.ValidPlan` (`origin/lane/gp-27-entitlements:backend-go/internal/adapters/entitlementstore/plans.go:36-66`) inside its own `FencedRead`. Payments never imports `entitlementstore` and never edits gp-27.

Ask:
1. Keep `rules.ParseSubscription(user map[string]any, retireProAlias bool)` and `ValidPlan(now, grant)` exported and side-effect free.
2. Treat any signature change as a two-unit change.

Payments derives the CAS revision (the document `UpdateTime`) itself.
